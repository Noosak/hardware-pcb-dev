# Hardware & PCB Pre-Design Rigor Rules

These rules complement `architecture-review` (first-principles rigor) and `cad` (`gemcad` execution/simulation tools) for electrical and PCB engineering.

## 1. Datasheet Zero-Hallucination Rule
- Never infer or recall exact IC pin numbers, pinout tables, Absolute Maximum Ratings, feedback reference voltages (`V_FB`), strapping states, or footprint pad dimensions from memory.
- Every active IC and critical passive entering a schematic or calculation MUST cite a local datasheet anchor (`datasheets/<part>.pdf#p<page>`). Use `scripts/extract_datasheet.py` (PyMuPDF) to extract structured tables and pinouts first.
- If a datasheet is not yet in the workspace, tag all unconfirmed part parameters explicitly as `[Datasheet Unverified]` and stop before finalizing schematic connections or footprint assignments.

## 2. Pre-Schematic Gate (`Abstract → Prove → Cross-Validate → Draw`)
Before drawing schematics or laying out a PCB for any non-trivial board:
1. **Freeze SSOT first**: Define `spec/board_spec.yaml` (fab profile + stackup), `spec/power_tree.yaml`, `spec/pinmux.yaml`, and `spec/interfaces.yaml` before schematic capture.
2. **Enforce physical domain orthogonality**: Keep Power/Hot-Loop, High-Speed Digital, Low-Noise Analog, Isolated, and Chassis/ESD return domains explicitly partitioned. Fix noise, ripple, overshoot, or thermal limiters in their owning hardware block rather than masking them in firmware.
3. **Prove discrete & worst-case corners**: Check power-tree acyclicity (DAG), IO back-feeding paths, worst-case logic level margins (`V_OH_min > V_IH_max`, `V_OL_max < V_IL_min`), component derating (`references/derating_baseline.yaml`), and MCU pinmux/strapping conflicts using deterministic scripts + `z3_smt`.
4. **Cross-validate continuous physics across two independent engines**:
   - Power sizing & analog circuits: `gemcad_power_and_spice_calc` / `MATLAB` (`control`/`signal`/`simulink`) ↔ `ngspice` (`ngspice_run_simulation` or `scripts/ngspice_dll_runner.py`).
   - Controlled impedance & high-speed channels: `MATLAB rfpcb` (`comsol_or_matlab_batch_run`) ↔ `gemcad_analyze_touchstone` & KiCad stackup/netclass rules.
   - Multi-rail power sequencing & fault latches: `TLA+` (discrete races/safe states) ↔ `ngspice` (real RC/PG delay windows).

## 3. Fab-Profile Anchoring & Tool Boundary
- Anchor every PCB stackup, trace width, clearance, via drill/annular ring, and impedance calculation to an explicit fab profile (default: `references/jlc_fab_profiles.yaml` for JLCPCB 2/4/6-layer standard processes) and verify live order parameters before tapeout.
- Never rely on visual inspection of dense schematic screenshots alone for sign-off; audit machine-readable artifacts (KiCad `.kicad_sch`/`.kicad_pcb`, exported netlists, BOM CSV, ERC/DRC JSON) and keep firmware pinmaps (`pinmap.h` / Devicetree `.overlay`) anchored to `spec/pinmux.yaml`.
- Reuse `cad` (`gemcad`) MCP tools (`comsol_or_matlab_batch_run`, `gemcad_power_and_spice_calc`, `gemcad_analyze_touchstone`, `kicad_pcb_and_drc`, `gemcad_query_model_db`, `gemcad_viewer_open`) wherever ready;
  use local scripts in `hardware-pcb-dev/scripts/` for SSOT checks, Datasheet extraction, BGA fanout checks, `.kicad_dru` generation, and headless `ngspice` / `kicad-cli` orchestration.
