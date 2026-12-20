#!/usr/bin/env python3
"""Unit tests for `hardware-pcb-dev` budgets, YAML references, and standalone CLI scripts."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
REFS_DIR = REPO_ROOT / "references"

sys.path.insert(0, str(SCRIPTS_DIR))
import verify_plugin  # noqa: E402


def _write_yaml(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8", newline="\n")


def _run_script(script_name: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / script_name), *args],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


class TestHardwarePcbDev(unittest.TestCase):
    def test_repo_budgets_and_lf(self) -> None:
        self.assertEqual(verify_plugin.check_repo_budgets(REPO_ROOT), [])

    def test_reference_and_template_yamls_load(self) -> None:
        yaml_paths = [
            REFS_DIR / "derating_baseline.yaml",
            REFS_DIR / "jlc_fab_profiles.yaml",
            *sorted((REFS_DIR / "ssot_templates").glob("*.yaml")),
        ]
        self.assertEqual(len(yaml_paths), 6)
        for path in yaml_paths:
            with self.subTest(yaml_file=path.name):
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
                self.assertIsInstance(data, dict)
                self.assertGreater(len(data), 0)

    def test_ssot_check_passes_valid_synthetic_spec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec_dir = Path(tmp)
            _write_yaml(
                spec_dir / "board_spec.yaml",
                {
                    "project_name": "synth_board",
                    "revision": "RevA",
                    "fab_profile": "jlc_4l_7628_1p6mm",
                    "environment": {"t_ambient_max_c": 45.0},
                },
            )
            _write_yaml(
                spec_dir / "power_tree.yaml",
                {
                    "rails": [
                        {
                            "name": "VIN_5V", "parent": None, "topology": "source",
                            "part": "USB_VBUS", "datasheet_anchor": "datasheets/usb.pdf#p1",
                            "v_min": 4.75, "v_nom": 5.0, "v_max": 5.25, "i_limit_min_a": 3.0,
                        },
                        {
                            "name": "VDD_3V3", "parent": "VIN_5V", "topology": "buck",
                            "part": "SYNTH_BUCK", "datasheet_anchor": "datasheets/buck.pdf#p2",
                            "v_min": 3.2, "v_nom": 3.3, "v_max": 3.4, "i_limit_min_a": 2.0,
                            "efficiency_min": 0.88, "r_theta_ja_c_per_w": 45.0,
                        },
                    ],
                    "loads": [{"name": "MCU_CORE", "rail": "VDD_3V3", "i_typ_a": 0.12, "i_peak_a": 0.35}],
                    "components_derating": [
                        {"refdes": "C_IN1", "kind": "mlcc_capacitor", "dielectric": "X7R", "rail": "VIN_5V", "v_rated": 16.0}
                    ],
                },
            )
            _write_yaml(
                spec_dir / "interfaces.yaml",
                {
                    "interfaces": [
                        {
                            "name": "I2C1", "driver_rail": "VDD_3V3", "receiver_rail": "VDD_3V3",
                            "always_co_powered": True,
                            "v_oh_min": 2.9, "v_ol_max": 0.4, "v_ih_max": 2.31, "v_il_min": 0.99,
                        }
                    ]
                },
            )
            _write_yaml(
                spec_dir / "pinmux.yaml",
                {
                    "device": {"part": "SYNTH_MCU", "datasheet_anchor": "datasheets/mcu.pdf#p4"},
                    "pins": [
                        {"pin": "PA9", "net": "UART1_TX", "firmware_symbol": "PIN_UART1_TX"},
                        {
                            "pin": "BOOT0", "net": "MCU_BOOT0", "boot_strapping": True,
                            "pull": "pulldown_10k", "boot_safe_state": "low", "firmware_symbol": "PIN_BOOT0",
                        },
                    ],
                },
            )
            proc = _run_script("ssot_z3_check.py", ["--spec-dir", str(spec_dir), "--strict-datasheets"])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(report["error_count"], 0)
            self.assertEqual(report["warning_count"], 0)
            self.assertIn("VDD_3V3", report["rail_summary"])

    def test_ssot_check_rejects_cycle_logic_and_cap_derating(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec_dir = Path(tmp)
            _write_yaml(spec_dir / "board_spec.yaml", {"project_name": "bad_board", "fab_profile": "jlc_4l_7628_1p6mm"})
            _write_yaml(
                spec_dir / "power_tree.yaml",
                {
                    "rails": [
                        {
                            "name": "RAIL_A", "parent": "RAIL_B", "topology": "buck",
                            "datasheet_anchor": "datasheets/a.pdf#p1",
                            "v_min": 4.8, "v_nom": 5.0, "v_max": 5.2, "i_limit_min_a": 2.0,
                        },
                        {
                            "name": "RAIL_B", "parent": "RAIL_A", "topology": "buck",
                            "datasheet_anchor": "datasheets/b.pdf#p1",
                            "v_min": 3.2, "v_nom": 3.3, "v_max": 3.4, "i_limit_min_a": 2.0,
                        },
                    ],
                    "loads": [{"name": "L1", "rail": "RAIL_B", "i_peak_a": 0.2}],
                    "components_derating": [
                        {"refdes": "C_BAD", "kind": "mlcc_capacitor", "dielectric": "X7R", "rail": "RAIL_A", "v_rated": 6.3}
                    ],
                },
            )
            _write_yaml(
                spec_dir / "interfaces.yaml",
                {
                    "interfaces": [
                        {
                            "name": "SIG_BAD", "driver_rail": "RAIL_A", "receiver_rail": "RAIL_A",
                            "always_co_powered": True,
                            "v_oh_min": 2.35, "v_ih_max": 2.31, "v_ol_max": 0.90, "v_il_min": 0.99,
                        }
                    ]
                },
            )
            _write_yaml(spec_dir / "pinmux.yaml", {})
            proc = _run_script("ssot_z3_check.py", ["--spec-dir", str(spec_dir)])
            self.assertNotEqual(proc.returncode, 0)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "FAIL")
            joined = "\n".join(report["errors"])
            self.assertIn("cycle detected", joined)
            self.assertIn("derating: MLCC C_BAD", joined)
            self.assertIn("logic-HIGH margin violation", joined)
            self.assertIn("logic-LOW margin violation", joined)

    def test_generate_kicad_dru_constraints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "board_spec.yaml"
            dru_path = Path(tmp) / "board.kicad_dru"
            _write_yaml(
                spec_path,
                {
                    "project_name": "dru_synth",
                    "revision": "RevA",
                    "fab_profile": "jlc_4l_7628_1p6mm",
                    "impedance_targets": [
                        {
                            "netclass": "USB_DP_DM", "type": "differential", "layer": "outer",
                            "verified_width_mm": 0.22, "verified_spacing_mm": 0.15, "zone_clearance_mm": 0.60,
                        }
                    ],
                    "fanout_zones": [
                        {
                            "refdes": "U1", "min_trace_width_mm": 0.09, "min_clearance_mm": 0.09,
                            "min_via_drill_mm": 0.30, "min_via_diameter_mm": 0.45,
                        }
                    ],
                    "clearance_rules": [
                        {"name": "pwr_to_analog", "netclass_a": "PWR_HOT", "netclass_b": "ANALOG_SENS", "min_clearance_mm": 0.50}
                    ],
                    "length_matching": [
                        {"name": "usb_skew", "netclass": "USB_DP_DM", "max_length_mm": 100.0, "max_skew_mm": 0.50}
                    ],
                },
            )
            proc = _run_script(
                "generate_kicad_dru.py",
                ["--board-spec", str(spec_path), "--fab-profiles", str(REFS_DIR / "jlc_fab_profiles.yaml"), "--out", str(dru_path)],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            dru_text = dru_path.read_text(encoding="utf-8")
            self.assertTrue(dru_text.startswith("(version 1)\n"))
            for expected in (
                "(constraint track_width (min 0.09mm) (opt 0.127mm))",
                "(constraint clearance (min 0.09mm) (opt 0.127mm))",
                "(constraint via_diameter (min 0.45mm) (opt 0.55mm))",
                "(constraint hole_size (min 0.3mm))",
                "(constraint annular_width (min 0.1mm))",
                "(constraint diff_pair_gap (opt 0.15mm))",
                "A.insideFootprint('U1')",
                "(constraint clearance (min 0.5mm))",
                "(constraint skew (max 0.5mm))",
            ):
                self.assertIn(expected, dru_text)

    def test_bga_fanout_check_pass_vip_and_fail(self) -> None:
        cases = [
            (["--pitch-mm", "0.8", "--pad-mm", "0.4", "--fab-profile", "jlc_4l_7628_1p6mm", "--array-rows", "12"],
             "DOGBONE_OK", True, None, "dogbone"),
            (["--pitch-mm", "0.65", "--pad-mm", "0.35", "--fab-profile", "jlc_4l_7628_1p6mm"],
             "VIP_REQUIRED", False, True, None),
            (["--pitch-mm", "0.4", "--pad-mm", "0.22", "--fab-profile", "jlc_2l_1p6mm", "--array-rows", "10"],
             "INFEASIBLE_AT_STANDARD_RULES", False, False, "blocked_by_fab_rules"),
        ]
        for args, verdict, dogbone_ok, vip_ok, strategy in cases:
            with self.subTest(verdict=verdict):
                proc = _run_script("bga_fanout_check.py", args)
                self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
                ev = json.loads(proc.stdout)["evaluations"][0]
                self.assertEqual(ev["verdict"], verdict)
                self.assertEqual(ev["dogbone"]["feasible"], dogbone_ok)
                if vip_ok is not None:
                    self.assertEqual(ev["via_in_pad"]["feasible"], vip_ok)
                if strategy is not None:
                    self.assertEqual(ev["full_grid_layer_estimate"]["strategy"], strategy)


if __name__ == "__main__":
    unittest.main()
