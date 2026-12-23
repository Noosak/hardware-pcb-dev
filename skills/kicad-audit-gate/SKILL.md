---
name: kicad-audit-gate
description: "KiCad automated schematic ERC, PCB DRC, custom .kicad_dru generation, netlist/BOM SSOT anti-drift auditing, firmware pinmap parity checking, fab DFM/DFT sign-off, 3D visual rendering, and Rev-A bring-up test planning. Use during schematic capture, PCB layout review, and pre-tapeout release."
---

# KiCad Automated Audit & Pre-Tapeout Gate

Prerequisite: freeze `spec/{board_spec,power_tree,pinmux,interfaces}.yaml` anchored to `references/jlc_fab_profiles.yaml` and `datasheets/<part>.pdf#p<page>` (`hardware-architecture`) before running this workflow.

Treat KiCad project artifacts (`.kicad_sch`, `.kicad_pcb`, `.kicad_pro`, `.kicad_dru`, exported netlists and BOMs) as verifiable source code subject to automated CI gates — never rely solely on eyeballing screenshots.

## 1. Tooling Priority (KiCad CLI + GemCAD)

- **Native KiCad CLI & `pcbnew`**: Primary default engine. `<plugin>/scripts/kicad_audit.py` wraps `kicad-cli` (`sch erc`, `sch export netlist/bom/pdf`, `pcb drc`, `pcb export gerbers/drill/pos/step`, `pcb render`, `jobset run`), resolving the binary via `--kicad-bin`, `KICAD_BIN`, or `PATH`.
- **Optional GemCAD Integration (`cad` plugin enabled)**:
  - When `cad` is enabled, optionally pair with `kicad_pcb_and_drc` and `gemcad_query_model_db` (SQLite queries over `ecad_layers`, `ecad_components`, `ecad_nets`, `ecad_drcs`).
  - Use `gemcad_viewer_open` for interactive 2D/3D inspection in the Side Panel.
  - When `cad` is disabled, use `scripts/kicad_audit.py` / `kicad-cli` and `pcbnew` directly.

## 2. Four-Stage Hardware Sign-Off Gates

### Gate 1 — Schematic ERC & SSOT Anti-Drift (`kicad-cli sch erc` + Netlist/BOM Audit)
- Zero ERC **errors**; every remaining ERC warning explicitly justified in a waiver table.
- **Netlist vs `spec/power_tree.yaml` & `spec/interfaces.yaml`**:
  - Verify all expected power rails exist and have valid decoupling capacitors.
  - Detect unbuffered cross-voltage-domain nets and powered-to-unpowered IO back-feed paths.
- **Pinmux vs Firmware Anti-Drift**:
  - Verify MCU/SoC schematic net names on every pin match `spec/pinmux.yaml` (and firmware `pins.h` / Devicetree `.overlay` when present).
  - Verify boot/strapping pins have explicit pull-up/pull-down resistors matching `boot_safe_state`.
- **BOM Derating Audit**:
  - Verify every passive/active part has MPN (or JLC LCSC C-code), package, voltage/power rating, and passes `references/derating_baseline.yaml`.

### Gate 2 — PCB Constraints, Geometry & DRC (`kicad-cli pcb drc` + `pcbnew` / optional `gemcad_query_model_db`)
- Generate the project's custom `.kicad_dru` directly from SSOT before layout via `scripts/generate_kicad_dru.py --board-spec spec/board_spec.yaml --out <project>.kicad_dru`:
  - Keeps KiCad's Push-and-Shove interactive router and `kicad-cli pcb drc` enforcing identical JLC fab limits and MATLAB-verified impedance widths/gaps.
  - Enforces local BGA neck-down zones, cross-domain clearances, and skew limits from the same file.
- Keep critical networks (switching power hot loops, crystals/clocks, low-noise analog, controlled-impedance/differential pairs, ESD discharge paths) strictly hand-routed with KiCad Push-and-Shove; use scripts/plugins (`Replicate Layout`, dogbone/VIP fanout) only for regular geometric repetition and never autoroute critical rails/high-speed buses.
- Verify KiCad Board Setup stackup, minimum trace width, clearance, via drill/diameter, copper-to-edge, and silkscreen rules meet or exceed the project's `jlc_fab_profiles.yaml` profile.
- Verify controlled-impedance netclasses match the MATLAB `rfpcb` verified trace widths/spacings.
- Zero DRC **errors** and zero unconnected items (`unrouted_count == 0`).
- Query `pcbnew` (or optional `gemcad_query_model_db` when `cad` is enabled) to confirm critical layout invariants:
  - Decoupling capacitors placed adjacent to IC power pins.
  - Power hot loops (Buck input cap -> switch -> inductor -> output cap -> GND) minimized.
  - Crystal load caps and tracks short, guarded, away from switching nodes.
  - No high-speed differential pairs crossing ground-plane splits.

### Gate 3 — Four-Perspective Pre-Tapeout Adversarial Review (Hardware `interrogate`)
Before exporting manufacturing files, inspect from 4 independent angles:
1. **Power & Thermal**: Current density (trace width & via count for peak current), thermal reliefs/vias under exposed pads, reverse-polarity/overvoltage protection.
2. **Signal & Protection**: ESD placement (closest to connector before branching), differential pair length matching, series termination, ADC reference cleanliness.
3. **DFM / DFA (JLC)**: Acid traps, tombstoning symmetry on 0402/0603 passives, pin-1 & diode/LED polarity silkscreen clearly visible outside courtyard, fiducials & tooling holes if PCBA SMT.
4. **DFT & Bring-Up**: Test points on every power rail + GND clips, 0Ω isolation resistors on major rails (allows testing power tree before powering MCU/loads), accessible SWD/UART/BOOT headers.

### Gate 4 — Reproducible Release & Rev-A Bring-Up Playbook
- Generate manufacturing outputs reproducibly via `kicad-cli jobset run` (plus `scripts/kicad_audit.py --sch <file> --pcb <file> --export-sch --render` for netlist/BOM/3D views): Gerber + Excellon Drill + BOM + CPL (JLC rotation-checked) + STEP + top/bottom 3D PNG renders (`kicad-cli pcb render`) inspected via `read_file` (or optional `gemcad_viewer_open` when `cad` is enabled).
- Write `docs/bringup_plan.md` BEFORE ordering boards:
  1. Unpowered rail-to-GND continuity/resistance check table.
  2. Current-limited bench PSU bring-up sequence (with 0Ω rail jumpers open first).
  3. Expected rail voltages, ripple limits, power-up sequencing oscilloscope captures, and first-flash checklist.

## Boundary & Stop Conditions

- **Out of boundary**: Automated ERC/DRC/netlist checks do not replace hands-on electrical bring-up, SI/EMI lab testing, or fab-side live CAM/stackup confirmation.
- **Forbidden wrong defaults**: Never sign off tapeout from dense schematic screenshots alone, ignore `unrouted_count > 0`, or autoroute critical power hot loops and controlled-impedance pairs.
- **Fail-closed stop**: Halt release export and emit `[BLOCKED_MISSING_PREREQ]` if `kicad-cli` or `spec/*.yaml` is missing, or `[BLOCKED_SPEC_UNANCHORED]` on unwaived ERC/DRC errors and missing MPN/LCSC anchors.
