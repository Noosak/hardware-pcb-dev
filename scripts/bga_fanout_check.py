#!/usr/bin/env python3
"""BGA & Fine-Pitch Fanout / Escape Routing Feasibility Checker against JLC Fab Profiles.

Computes exact dogbone vs. via-in-pad (VIP) clearance margins, routing channels between
adjacent vias/pads, whether local neck-down is required, and minimum signal-layer estimate.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FAB_PROFILES = PLUGIN_ROOT / "references" / "jlc_fab_profiles.yaml"


def load_profiles(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data.get("profiles") or {}


def evaluate_profile(
    profile_name: str,
    profile: dict[str, Any],
    pitch_mm: float,
    pad_mm: float,
    via_drill_override: float | None,
    via_pad_override: float | None,
    trace_override: float | None,
    clearance_override: float | None,
    array_rows: int | None,
) -> dict[str, Any]:
    dr = profile.get("design_rules") or {}
    min_trace = float(trace_override if trace_override is not None else dr["min_trace_width_mm"])
    rec_trace = float(dr.get("recommended_trace_width_mm", min_trace))
    min_clr = float(clearance_override if clearance_override is not None else dr["min_clearance_mm"])
    rec_clr = float(dr.get("recommended_clearance_mm", min_clr))
    via_drill = float(via_drill_override if via_drill_override is not None else dr["min_via_drill_mm"])
    via_pad = float(via_pad_override if via_pad_override is not None else dr["min_via_diameter_mm"])
    vip_avail = bool(dr.get("via_in_pad_epoxy_available", False))

    # 1. Outer top-layer escape channel between adjacent BGA pads
    top_channel_mm = pitch_mm - pad_mm
    top_traces_min = (
        max(0, math.floor((top_channel_mm - min_clr) / (min_trace + min_clr)))
        if top_channel_mm > min_clr
        else 0
    )
    top_traces_rec = (
        max(0, math.floor((top_channel_mm - rec_clr) / (rec_trace + rec_clr)))
        if top_channel_mm > rec_clr
        else 0
    )

    # 2. Dogbone via placed at diagonal midpoint between 4 BGA pads
    diag_dist = math.sqrt(2.0) * pitch_mm
    dogbone_pad_to_via_gap = (diag_dist - pad_mm - via_pad) / 2.0
    dogbone_feasible = dogbone_pad_to_via_gap >= min_clr

    # Inner-layer routing channel between two orthogonally adjacent vias (pitch = P)
    via_channel_mm = pitch_mm - via_pad
    inner_traces_min = (
        max(0, math.floor((via_channel_mm - min_clr) / (min_trace + min_clr)))
        if via_channel_mm > min_clr
        else 0
    )
    inner_traces_rec = (
        max(0, math.floor((via_channel_mm - rec_clr) / (rec_trace + rec_clr)))
        if via_channel_mm > rec_clr
        else 0
    )

    # 3. Via-in-Pad (VIP) evaluation (JLC 6L+ 0.15/0.30mm resin-filled free; 4L paid)
    vip_drill = min(via_drill, 0.20 if pitch_mm >= 0.65 else 0.15)
    vip_pad = min(via_pad, max(vip_drill + 0.15, 0.30))
    vip_channel_mm = pitch_mm - vip_pad
    vip_traces_min = (
        max(0, math.floor((vip_channel_mm - min_clr) / (min_trace + min_clr)))
        if vip_channel_mm > min_clr
        else 0
    )
    vip_pad_fits = vip_pad <= pad_mm + 0.05  # small annular overhang tolerated if mask clearance holds
    vip_pad_to_pad_ok = (pitch_mm - max(pad_mm, vip_pad)) >= min_clr
    vip_feasible = vip_avail and vip_pad_to_pad_ok

    neckdown_required = (inner_traces_min > inner_traces_rec) or (top_traces_min > top_traces_rec)

    # Optional rough full-matrix signal-layer escape estimate
    # Outer ring 1 exits directly on top; ring 2 exits via top channel (if top_traces_min >= 1).
    # Each additional inner signal layer escapes (1 + inner_traces_min) rings if VIP, or inner_traces_min rings if dogbone.
    layer_est = None
    if array_rows and array_rows >= 4:
        rings = math.ceil(array_rows / 2)
        top_rings = 1 + (1 if top_traces_min >= 1 else 0)
        rem_rings = max(0, rings - top_rings)
        if dogbone_feasible and inner_traces_min >= 1:
            inner_sig_layers = math.ceil(rem_rings / inner_traces_min)
            layer_est = {
                "strategy": "dogbone",
                "total_rings": rings,
                "estimated_signal_layers": 1 + inner_sig_layers,
            }
        elif vip_feasible and vip_traces_min >= 1:
            inner_sig_layers = math.ceil(rem_rings / vip_traces_min)
            layer_est = {
                "strategy": "via_in_pad",
                "total_rings": rings,
                "estimated_signal_layers": 1 + inner_sig_layers,
            }
        else:
            layer_est = {
                "strategy": "blocked_by_fab_rules",
                "total_rings": rings,
                "estimated_signal_layers": None,
            }

    if dogbone_feasible and inner_traces_min >= 1:
        verdict = "DOGBONE_OK"
    elif vip_feasible and vip_traces_min >= 1:
        verdict = "VIP_REQUIRED"
    else:
        verdict = "INFEASIBLE_AT_STANDARD_RULES"

    return {
        "profile": profile_name,
        "layers": profile.get("layers"),
        "verdict": verdict,
        "neckdown_required": neckdown_required,
        "rules_used_mm": {
            "min_trace": min_trace,
            "min_clearance": min_clr,
            "via_drill": via_drill,
            "via_pad": via_pad,
        },
        "top_escape": {
            "pad_to_pad_channel_mm": round(top_channel_mm, 4),
            "max_traces_at_min_rule": top_traces_min,
            "max_traces_at_rec_rule": top_traces_rec,
        },
        "dogbone": {
            "feasible": dogbone_feasible,
            "pad_to_via_gap_mm": round(dogbone_pad_to_via_gap, 4),
            "via_to_via_channel_mm": round(via_channel_mm, 4),
            "inner_traces_per_channel_min": inner_traces_min,
            "inner_traces_per_channel_rec": inner_traces_rec,
        },
        "via_in_pad": {
            "available_in_profile": vip_avail,
            "feasible": vip_feasible,
            "assumed_vip_drill_pad_mm": [round(vip_drill, 3), round(vip_pad, 3)],
            "fits_within_pad": vip_pad_fits,
            "inner_traces_per_channel_min": vip_traces_min,
        },
        "full_grid_layer_estimate": layer_est,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Check BGA/fine-pitch fanout feasibility against JLC fab rules")
    parser.add_argument("--pitch-mm", type=float, required=True, help="BGA ball pitch in mm (e.g. 0.8, 0.65, 0.5)")
    parser.add_argument("--pad-mm", type=float, default=None, help="BGA SMD pad diameter in mm (default: 0.55 * pitch)")
    parser.add_argument("--fab-profile", type=str, default=None, help="Specific JLC profile name (omit to evaluate all 4L/6L profiles)")
    parser.add_argument("--fab-profiles-file", type=Path, default=DEFAULT_FAB_PROFILES)
    parser.add_argument("--via-drill-mm", type=float, default=None)
    parser.add_argument("--via-pad-mm", type=float, default=None)
    parser.add_argument("--trace-mm", type=float, default=None)
    parser.add_argument("--clearance-mm", type=float, default=None)
    parser.add_argument("--array-rows", type=int, default=None, help="Optional BGA grid side length (e.g. 16 for 16x16)")
    args = parser.parse_args()

    pad_estimated = args.pad_mm is None
    pad_mm = args.pad_mm if args.pad_mm is not None else round(0.55 * args.pitch_mm, 3)

    profiles = load_profiles(args.fab_profiles_file)
    target_names = [args.fab_profile] if args.fab_profile else list(profiles.keys())

    evaluations = []
    for name in target_names:
        if name not in profiles:
            raise SystemExit(f"Unknown fab profile '{name}'. Known: {sorted(profiles.keys())}")
        evaluations.append(
            evaluate_profile(
                name,
                profiles[name],
                pitch_mm=args.pitch_mm,
                pad_mm=pad_mm,
                via_drill_override=args.via_drill_mm,
                via_pad_override=args.via_pad_mm,
                trace_override=args.trace_mm,
                clearance_override=args.clearance_mm,
                array_rows=args.array_rows,
            )
        )

    output = {
        "pitch_mm": args.pitch_mm,
        "pad_mm": pad_mm,
        "pad_estimated_from_pitch": pad_estimated,
        "evaluations": evaluations,
    }
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
