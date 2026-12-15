#!/usr/bin/env python3
"""Pre-schematic Hardware SSOT Validator (Power DAG, Derating, Logic Margins, Pinmux/Strapping).

Checks spec/{board_spec,power_tree,pinmux,interfaces}.yaml against
references/derating_baseline.yaml and references/jlc_fab_profiles.yaml.
Exits 0 only when zero hard errors occur.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DERATING = PLUGIN_ROOT / "references" / "derating_baseline.yaml"
DEFAULT_FAB_PROFILES = PLUGIN_ROOT / "references" / "jlc_fab_profiles.yaml"


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def check_power_tree(
    power_tree: dict[str, Any],
    board_spec: dict[str, Any],
    derating: dict[str, Any],
    errors: list[str],
    warnings: list[str],
    strict_datasheets: bool,
) -> dict[str, Any]:
    rails_list = power_tree.get("rails") or []
    loads_list = power_tree.get("loads") or []
    comps_list = power_tree.get("components_derating") or []
    rules = derating.get("rules") or {}
    t_amb_max = float(
        (board_spec.get("environment") or {}).get(
            "t_ambient_max_c", derating.get("ambient_temp_default_c", 45.0)
        )
    )

    rails: dict[str, dict[str, Any]] = {}
    children: dict[str, list[str]] = defaultdict(list)

    for r in rails_list:
        name = r.get("name")
        if not name:
            errors.append("power_tree: rail entry missing 'name'")
            continue
        if name in rails:
            errors.append(f"power_tree: duplicate rail '{name}'")
            continue
        rails[name] = r
        v_min, v_nom, v_max = r.get("v_min"), r.get("v_nom"), r.get("v_max")
        if None in (v_min, v_nom, v_max) or not (v_min <= v_nom <= v_max) or v_min < 0:
            errors.append(f"power_tree: rail '{name}' invalid voltage range ({v_min}, {v_nom}, {v_max})")
        anchor = str(r.get("datasheet_anchor") or "")
        if not anchor or "Unverified" in anchor:
            msg = f"power_tree: rail '{name}' ({r.get('part')}) missing verified datasheet_anchor"
            (errors if strict_datasheets else warnings).append(msg)

    # Check parent existence & DAG acyclicity
    for name, r in rails.items():
        parent = r.get("parent")
        if parent is not None:
            if parent not in rails:
                errors.append(f"power_tree: rail '{name}' references unknown parent '{parent}'")
            else:
                children[parent].append(name)

    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

    def dfs_cycle(node: str, path: list[str]) -> None:
        state[node] = 1
        for nxt in children.get(node, []):
            if state.get(nxt, 0) == 1:
                errors.append(f"power_tree: cycle detected: {' -> '.join(path + [nxt])}")
            elif state.get(nxt, 0) == 0:
                dfs_cycle(nxt, path + [nxt])
        state[node] = 2

    for name in rails:
        if state.get(name, 0) == 0:
            dfs_cycle(name, [name])

    # Direct loads per rail
    direct_peak: dict[str, float] = defaultdict(float)
    direct_typ: dict[str, float] = defaultdict(float)
    for ld in loads_list:
        rname = ld.get("rail")
        if rname not in rails:
            errors.append(f"power_tree: load '{ld.get('name')}' references unknown rail '{rname}'")
            continue
        direct_peak[rname] += float(ld.get("i_peak_a", 0.0))
        direct_typ[rname] += float(ld.get("i_typ_a", 0.0))

    # Recursive current & thermal propagation (only if acyclic)
    total_peak: dict[str, float] = {}
    rail_summary: dict[str, Any] = {}
    reg_rules = rules.get("regulator_and_ic") or {}
    headroom_min = float(reg_rules.get("min_current_headroom_ratio", 1.25))
    tj_max_limit = float(reg_rules.get("max_junction_temp_c", 105.0))
    ldo_dropout_margin = float(reg_rules.get("ldo_min_dropout_margin_v", 0.15))

    def compute_peak(name: str, visiting: set[str]) -> float:
        if name in total_peak:
            return total_peak[name]
        if name in visiting:
            return direct_peak[name]
        visiting.add(name)
        i_out = direct_peak[name]
        for child_name in children.get(name, []):
            child = rails[child_name]
            i_child = compute_peak(child_name, visiting)
            topo = str(child.get("topology", "buck")).lower()
            if topo == "ldo":
                i_draw = i_child + float(child.get("i_q_ma", 0.0)) / 1000.0
            else:
                eff = max(0.1, float(child.get("efficiency_min", 0.85)))
                v_in_min = max(0.1, float(rails[name]["v_min"]))
                v_out_max = float(child["v_max"])
                i_draw = (v_out_max * i_child) / (v_in_min * eff)
            i_out += i_draw
        visiting.remove(name)
        total_peak[name] = i_out
        return i_out

    for name, r in rails.items():
        i_pk = compute_peak(name, set())
        i_lim = float(r.get("i_limit_min_a", 0.0))
        ratio = (i_lim / i_pk) if i_pk > 0 else float("inf")
        if i_pk > 0 and i_lim < i_pk * headroom_min:
            errors.append(
                f"power_tree: rail '{name}' current headroom violation: "
                f"i_limit_min={i_lim:.3f}A < {headroom_min:.2f} * i_peak={i_pk:.3f}A"
            )

        topo = str(r.get("topology", "source")).lower()
        parent_name = r.get("parent")
        p_diss = 0.0
        tj_est = None
        if parent_name and parent_name in rails:
            p_rail = rails[parent_name]
            if topo == "ldo":
                v_drop = float(r.get("v_dropout_v", 0.0))
                headroom_v = float(p_rail["v_min"]) - float(r["v_max"])
                if headroom_v < v_drop + ldo_dropout_margin:
                    errors.append(
                        f"power_tree: LDO '{name}' dropout margin violation: "
                        f"V_in_min({p_rail['v_min']}V) - V_out_max({r['v_max']}V) = {headroom_v:.3f}V "
                        f"< V_dropout({v_drop}V) + margin({ldo_dropout_margin}V)"
                    )
                p_diss = (float(p_rail["v_max"]) - float(r["v_min"])) * i_pk
            elif topo in ("buck", "boost", "buck_boost", "4switch_buck_boost"):
                eff = max(0.1, float(r.get("efficiency_min", 0.85)))
                p_out = float(r["v_max"]) * i_pk
                p_diss = p_out * (1.0 / eff - 1.0)
            r_theta = r.get("r_theta_ja_c_per_w")
            if r_theta is not None:
                tj_est = t_amb_max + p_diss * float(r_theta)
                if tj_est > tj_max_limit:
                    errors.append(
                        f"power_tree: rail '{name}' thermal violation: "
                        f"Tj_est={tj_est:.1f}C > {tj_max_limit:.1f}C "
                        f"(T_amb={t_amb_max}C, P_diss={p_diss:.3f}W, R_theta_JA={r_theta}C/W)"
                    )

        rail_summary[name] = {
            "i_peak_total_a": round(i_pk, 4),
            "i_limit_min_a": i_lim,
            "headroom_ratio": round(ratio, 3) if ratio != float("inf") else None,
            "p_diss_worst_w": round(p_diss, 4),
            "tj_est_worst_c": round(tj_est, 2) if tj_est is not None else None,
        }

    # Component derating checks
    for comp in comps_list:
        ref = comp.get("refdes", "?")
        kind = str(comp.get("kind", "")).lower()
        rname = comp.get("rail")
        v_op_max = float(rails[rname]["v_max"]) if rname in rails else float(comp.get("v_op_max", 0.0))

        if kind == "mlcc_capacitor":
            diel = str(comp.get("dielectric", "X7R")).upper()
            v_rated = float(comp.get("v_rated", 0.0))
            mlcc_r = rules.get("mlcc_capacitor") or {}
            max_ratio = float(
                mlcc_r.get("c0g_np0_max_voltage_ratio", 0.70)
                if diel in ("C0G", "NP0")
                else mlcc_r.get("max_voltage_ratio", 0.50)
            )
            if v_rated <= 0 or (v_op_max / v_rated) > max_ratio:
                errors.append(
                    f"derating: MLCC {ref} ({diel}) V_op_max={v_op_max}V / V_rated={v_rated}V "
                    f"exceeds {max_ratio*100:.0f}% limit"
                )
        elif kind == "resistor":
            p_op = float(comp.get("p_worst_w", 0.0))
            p_rated = float(comp.get("p_rated_w", 0.0))
            max_p_ratio = float((rules.get("resistor") or {}).get("max_power_ratio", 0.50))
            if p_rated <= 0 or (p_op / p_rated) > max_p_ratio:
                errors.append(
                    f"derating: Resistor {ref} P_worst={p_op}W / P_rated={p_rated}W "
                    f"exceeds {max_p_ratio*100:.0f}% limit"
                )
        elif kind == "inductor":
            ind_r = rules.get("inductor") or {}
            i_pk_w = float(comp.get("i_peak_worst_a", 0.0))
            i_sat = float(comp.get("i_sat_a", 0.0))
            i_rms = float(comp.get("i_rms_a", 0.0))
            min_sat = float(ind_r.get("min_isat_to_ipeak_ratio", 1.30))
            if i_pk_w > 0 and i_sat < i_pk_w * min_sat:
                errors.append(
                    f"derating: Inductor {ref} I_sat={i_sat}A < {min_sat:.2f} * I_peak={i_pk_w}A"
                )
            if rname in total_peak and i_rms > 0:
                min_rms = float(ind_r.get("min_irms_to_iload_ratio", 1.25))
                if i_rms < total_peak[rname] * min_rms:
                    errors.append(
                        f"derating: Inductor {ref} I_rms={i_rms}A < {min_rms:.2f} * I_load={total_peak[rname]:.3f}A"
                    )
        elif kind == "mosfet":
            m_r = rules.get("mosfet") or {}
            vds_pk = float(comp.get("v_ds_peak", v_op_max))
            vds_max = float(comp.get("v_ds_max", 0.0))
            max_vds = float(m_r.get("max_vds_ratio", 0.75))
            if vds_max <= 0 or (vds_pk / vds_max) > max_vds:
                errors.append(
                    f"derating: MOSFET {ref} V_ds_peak={vds_pk}V / V_ds_max={vds_max}V "
                    f"exceeds {max_vds*100:.0f}% limit"
                )

    return rail_summary


def check_interfaces(
    interfaces: dict[str, Any],
    power_tree: dict[str, Any],
    derating: dict[str, Any],
    errors: list[str],
    warnings: list[str],
) -> None:
    rails = {r["name"]: r for r in (power_tree.get("rails") or []) if "name" in r}
    logic_r = (derating.get("rules") or {}).get("logic_interface") or {}
    min_hi = float(logic_r.get("min_high_noise_margin_v", 0.20))
    min_lo = float(logic_r.get("min_low_noise_margin_v", 0.20))

    for iface in interfaces.get("interfaces") or []:
        name = iface.get("name", "?")
        drv = iface.get("driver_rail")
        rcv = iface.get("receiver_rail")
        if drv and drv not in rails:
            errors.append(f"interfaces: '{name}' references unknown driver_rail '{drv}'")
        if rcv and rcv not in rails:
            errors.append(f"interfaces: '{name}' references unknown receiver_rail '{rcv}'")
        if drv and rcv and drv != rcv:
            co_powered = bool(iface.get("always_co_powered", False))
            has_iso = bool(iface.get("level_shifter_or_isolator", False))
            if not co_powered and not has_iso:
                errors.append(
                    f"interfaces: '{name}' crosses power domains ({drv} -> {rcv}) with "
                    f"always_co_powered=false and no level_shifter_or_isolator (IO back-feed risk)"
                )

        v_oh = iface.get("v_oh_min")
        v_ih = iface.get("v_ih_max")
        v_ol = iface.get("v_ol_max")
        v_il = iface.get("v_il_min")
        if v_oh is not None and v_ih is not None:
            margin_hi = float(v_oh) - float(v_ih)
            if margin_hi < min_hi:
                errors.append(
                    f"interfaces: '{name}' logic-HIGH margin violation: "
                    f"V_OH_min({v_oh}V) - V_IH_max({v_ih}V) = {margin_hi:.3f}V < {min_hi:.3f}V"
                )
        if v_ol is not None and v_il is not None:
            margin_lo = float(v_il) - float(v_ol)
            if margin_lo < min_lo:
                errors.append(
                    f"interfaces: '{name}' logic-LOW margin violation: "
                    f"V_IL_min({v_il}V) - V_OL_max({v_ol}V) = {margin_lo:.3f}V < {min_lo:.3f}V"
                )


def check_pinmux(
    pinmux: dict[str, Any],
    errors: list[str],
    warnings: list[str],
    strict_datasheets: bool,
) -> None:
    if not pinmux:
        return
    dev = pinmux.get("device") or {}
    anchor = str(dev.get("datasheet_anchor") or "")
    if not anchor or "Unverified" in anchor:
        msg = f"pinmux: device '{dev.get('part')}' missing verified datasheet_anchor"
        (errors if strict_datasheets else warnings).append(msg)

    seen_pins: dict[str, str] = {}
    seen_fw_syms: dict[str, str] = {}
    for entry in pinmux.get("pins") or []:
        pin = str(entry.get("pin", "")).strip()
        net = str(entry.get("net", "")).strip()
        fw = str(entry.get("firmware_symbol", "")).strip()
        if not pin:
            errors.append(f"pinmux: entry for net '{net}' missing physical 'pin'")
            continue
        if pin in seen_pins:
            errors.append(f"pinmux: pin conflict on '{pin}' ({seen_pins[pin]} vs {net})")
        seen_pins[pin] = net
        if fw:
            if fw in seen_fw_syms:
                errors.append(f"pinmux: duplicate firmware_symbol '{fw}' on pins {seen_fw_syms[fw]} and {pin}")
            seen_fw_syms[fw] = pin
        if entry.get("boot_strapping"):
            pull = str(entry.get("pull") or "none").lower()
            safe_state = entry.get("boot_safe_state")
            if pull == "none" or not safe_state:
                errors.append(
                    f"pinmux: boot_strapping pin '{pin}' ({net}) MUST define explicit 'pull' and 'boot_safe_state'"
                )


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Hardware SSOT YAML files")
    parser.add_argument("--spec-dir", type=Path, required=True, help="Directory containing board_spec/power_tree/pinmux/interfaces YAML")
    parser.add_argument("--derating", type=Path, default=DEFAULT_DERATING)
    parser.add_argument("--fab-profiles", type=Path, default=DEFAULT_FAB_PROFILES)
    parser.add_argument("--strict-datasheets", action="store_true", help="Treat unverified datasheet anchors as hard errors")
    args = parser.parse_args()

    board_spec = load_yaml(args.spec_dir / "board_spec.yaml")
    power_tree = load_yaml(args.spec_dir / "power_tree.yaml")
    pinmux = load_yaml(args.spec_dir / "pinmux.yaml")
    interfaces = load_yaml(args.spec_dir / "interfaces.yaml")
    derating = load_yaml(args.derating)
    fab_profiles = load_yaml(args.fab_profiles)

    errors: list[str] = []
    warnings: list[str] = []

    fab_name = board_spec.get("fab_profile")
    known_fabs = (fab_profiles.get("profiles") or {}).keys()
    if fab_name and fab_name not in known_fabs:
        errors.append(f"board_spec: unknown fab_profile '{fab_name}' (known: {sorted(known_fabs)})")

    rail_summary = check_power_tree(power_tree, board_spec, derating, errors, warnings, args.strict_datasheets)
    check_interfaces(interfaces, power_tree, derating, errors, warnings)
    check_pinmux(pinmux, errors, warnings, args.strict_datasheets)

    report = {
        "status": "PASS" if not errors else "FAIL",
        "fab_profile": fab_name,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "rail_summary": rail_summary,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
