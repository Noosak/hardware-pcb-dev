#!/usr/bin/env python3
"""KiCad Automated Audit & Release Gate CLI Wrapper.

Locates `kicad-cli` portably via `--kicad-bin`, `KICAD_BIN`, `PATH`, or standard
macOS app bundle location, and runs:
- Schematic ERC (JSON) + Netlist/BOM export
- PCB DRC (JSON) + 3D top/bottom PNG renders
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def find_kicad_cli(explicit_bin: Path | None = None) -> Path:
    exe_names = ("kicad-cli.exe", "kicad-cli") if sys.platform == "win32" else ("kicad-cli",)

    def check_dir(d: Path) -> Path | None:
        for name in exe_names:
            p = d / name
            if p.exists():
                return p
        return None

    if explicit_bin:
        found = check_dir(explicit_bin)
        if found:
            return found

    env_bin = os.environ.get("KICAD_BIN")
    if env_bin:
        found = check_dir(Path(env_bin))
        if found:
            return found

    which_cli = shutil.which("kicad-cli")
    if which_cli:
        return Path(which_cli)

    if sys.platform == "darwin":
        mac_cli = Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")
        if mac_cli.exists():
            return mac_cli

    raise FileNotFoundError(
        "kicad-cli not found. Add KiCad bin directory to PATH, set KICAD_BIN, or pass --kicad-bin."
    )


def run_cmd(cmd: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def run_erc(cli: Path, sch: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / f"{sch.stem}.erc.json"
    rc, out, err = run_cmd(
        [str(cli), "sch", "erc", "--format", "json", "--severity-all", "-o", str(report), str(sch)]
    )
    summary: dict[str, Any] = {"command_rc": rc, "report": str(report), "stderr": err}
    if report.exists():
        data = json.loads(report.read_text(encoding="utf-8"))
        violations = []
        for sheet in data.get("sheets", []):
            violations.extend(sheet.get("violations", []))
        err_cnt = sum(1 for v in violations if v.get("severity") == "error")
        warn_cnt = sum(1 for v in violations if v.get("severity") == "warning")
        summary.update({"errors": err_cnt, "warnings": warn_cnt, "pass": err_cnt == 0})
    return summary


def run_drc(cli: Path, pcb: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    report = out_dir / f"{pcb.stem}.drc.json"
    rc, out, err = run_cmd(
        [
            str(cli),
            "pcb",
            "drc",
            "--format",
            "json",
            "--severity-all",
            "--refill-zones",
            "-o",
            str(report),
            str(pcb),
        ]
    )
    summary: dict[str, Any] = {"command_rc": rc, "report": str(report), "stderr": err}
    if report.exists():
        data = json.loads(report.read_text(encoding="utf-8"))
        violations = data.get("violations", [])
        unconnected = data.get("unconnected_items", [])
        err_cnt = sum(1 for v in violations if v.get("severity") == "error")
        warn_cnt = sum(1 for v in violations if v.get("severity") == "warning")
        summary.update(
            {
                "errors": err_cnt,
                "warnings": warn_cnt,
                "unconnected_count": len(unconnected),
                "pass": err_cnt == 0 and len(unconnected) == 0,
            }
        )
    return summary


def export_sch_artifacts(cli: Path, sch: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    netlist = out_dir / f"{sch.stem}.net"
    bom = out_dir / f"{sch.stem}.bom.csv"
    rc_net, _, err_net = run_cmd([str(cli), "sch", "export", "netlist", "-o", str(netlist), str(sch)])
    rc_bom, _, err_bom = run_cmd([str(cli), "sch", "export", "bom", "-o", str(bom), str(sch)])
    return {
        "netlist": {"path": str(netlist), "rc": rc_net, "stderr": err_net},
        "bom": {"path": str(bom), "rc": rc_bom, "stderr": err_bom},
    }


def render_pcb_views(cli: Path, pcb: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    top_png = out_dir / f"{pcb.stem}_top.png"
    bot_png = out_dir / f"{pcb.stem}_bottom.png"
    rc_t, _, err_t = run_cmd(
        [str(cli), "pcb", "render", "--side", "top", "--quality", "high", "-o", str(top_png), str(pcb)]
    )
    rc_b, _, err_b = run_cmd(
        [str(cli), "pcb", "render", "--side", "bottom", "--quality", "high", "-o", str(bot_png), str(pcb)]
    )
    return {
        "top_png": {"path": str(top_png), "rc": rc_t, "stderr": err_t},
        "bottom_png": {"path": str(bot_png), "rc": rc_b, "stderr": err_b},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="KiCad Automated Audit Gate")
    parser.add_argument("--sch", type=Path, default=None, help="Path to .kicad_sch")
    parser.add_argument("--pcb", type=Path, default=None, help="Path to .kicad_pcb")
    parser.add_argument("--out-dir", type=Path, default=Path("build/audit"), help="Output directory")
    parser.add_argument("--export-sch", action="store_true", help="Export netlist + BOM CSV")
    parser.add_argument("--render", action="store_true", help="Render 3D top & bottom PNG views")
    parser.add_argument("--kicad-bin", type=Path, default=None, help="Optional KiCad bin directory")
    args = parser.parse_args()

    cli = find_kicad_cli(args.kicad_bin)
    rc_ver, ver_out, _ = run_cmd([str(cli), "version"])
    results: dict[str, Any] = {"kicad_cli": str(cli), "version": ver_out, "version_rc": rc_ver}

    overall_pass = True
    if args.sch:
        erc = run_erc(cli, args.sch, args.out_dir)
        results["erc"] = erc
        if not erc.get("pass", False):
            overall_pass = False
        if args.export_sch:
            results["sch_exports"] = export_sch_artifacts(cli, args.sch, args.out_dir)

    if args.pcb:
        drc = run_drc(cli, args.pcb, args.out_dir)
        results["drc"] = drc
        if not drc.get("pass", False):
            overall_pass = False
        if args.render:
            results["renders"] = render_pcb_views(cli, args.pcb, args.out_dir)

    results["status"] = "PASS" if overall_pass else "FAIL"
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0 if overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
