---
name: pcb-cross-verification
description: "Multi-engine pre-schematic hardware verification methodology pairing Z3 SMT (worst-case corners, pinmux, power DAG, derating), MATLAB (rfpcb impedance/S-params, control/simulink loop stability, signal filters), KiCad ngspice (transient/AC/Monte-Carlo), GemCAD power/Touchstone calculators, and TLA+ (power sequencing & fault state machines) for independent cross-validation before PCB layout."
---

# Pre-Schematic Multi-Engine Cross-Verification

Prerequisite: freeze `spec/{board_spec,power_tree,pinmux,interfaces}.yaml` anchored to `references/jlc_fab_profiles.yaml` and `datasheets/<part>.pdf#p<page>` (`hardware-architecture`) before running this workflow.

Never rely on typical-value hand calculations or a single solver before committing a design to schematic and PCB layout. Pair two independent engines for every critical electrical invariant so modeling mistakes or tool bugs are caught immediately.

## 1. Engine Routing & Cross-Validation Matrix

| Verification Domain | Primary Engine | Independent Cross-Check Engine | Pass Criterion |
| :--- | :--- | :--- | :--- |
| **Power tree DAG, current headroom, derating, worst-case logic levels, pinmux/strapping** | **Deterministic SSOT + Z3 SMT** (`scripts/ssot_z3_check.py` + `z3_smt` MCP) | **Python `sympy`/`numpy`** or **MATLAB `optim`** | `UNSAT` on negated invariant + `check_vacuity=True` (`SAT` witness); zero pin/strapping/backfeed conflicts |
| **DC-DC / LDO sizing, divider tolerance, I2C pull-ups, rail LC filters** | **Local `scripts/ngspice_dll_runner.py` / `ngspice`** (optional `gemcad_power_and_spice_calc` when `cad` plugin is enabled) | **Python `sympy`/`numpy`** or **Z3 SMT** worst-case divider/operating checks | Ripple, droop, DC operating point, and rise time match within expected modeling tolerance (`<5–10%`) |
| **Control loop stability (Buck/Boost compensation, op-amp phase margin, active filters)** | **MATLAB** (local `matlab -batch`, or optional `comsol_or_matlab_batch_run` when `cad` enabled; `control` / `slcontrol` / `signal` / `simulink`) | **Headless `ngspice` `.ac` & `.tran`** | Phase margin `>= 45°` (target `>= 55°`), gain margin `>= 10 dB`, step overshoot agrees between linear & nonlinear models |
| **Controlled impedance & high-speed traces (50Ω, 90Ω USB, 100Ω diff, RF)** | **MATLAB `rfpcb` / `rf` / `serdes`** anchored to `references/jlc_fab_profiles.yaml` | **Optional `gemcad_analyze_touchstone`** (`.s2p`/`.s4p` TDR & IL/RL when `cad` enabled) + **JLC live stackup check** | Target `Z0` within `±5%` nominal (leaving room for JLC `±10%` fab tolerance); S11/S21 meet protocol budget |
| **Multi-rail power sequencing, BOD/WDT reset races, fault latches** | **TLA+ / TLC** (`protocol-model-checking`, with mandatory `*_Buggy.cfg` mutation kill) | **Headless `ngspice` `.tran`** with real RC/PG/EN thresholds & component tolerances | Safe state under every power-loss/short interleaving; real RC timing satisfies TLA+ ordering assumptions |

## 2. Standard Execution Procedure

### Step A — Run Deterministic SSOT & Z3 Worst-Case Gate
1. Run `python <plugin>/scripts/ssot_z3_check.py --spec-dir spec/ --derating <plugin>/references/derating_baseline.yaml`.
2. For custom algebraic or worst-case corner invariants (e.g., feedback divider + reference tolerance + temperature drift vs IC min/max rail window, or ADC input clipping across sensor & divider corners), invoke `z3_smt` (`prove_property` / `prove_batch`) with `check_vacuity=True`.
3. Fix every counterexample in `spec/*.yaml` before moving to continuous simulation.

### Step B — Run Dual-Engine Analog / Power Cross-Validation
1. When the `cad` plugin is enabled, optionally size regulators and passive networks with `gemcad_power_and_spice_calc`; when `cad` is disabled, use Python analytical checks + `scripts/ngspice_dll_runner.py` directly.
2. Verify small-signal frequency response, filter roll-off, or compensation loop margins in **MATLAB** (local `matlab -batch`, or optional `comsol_or_matlab_batch_run(solver="matlab", script_code=...)` when `cad` is enabled). Always emit `GEMCAD_RESULT_JSON:<json>` from MATLAB scripts for machine-readable comparison.
3. Verify nonlinear transient behavior (startup inrush, load-step droop, saturation, diode drop, TVS clamping) in **ngspice**:
   - Prefer `ngspice_run_simulation` when the `cad` plugin is enabled and standalone `ngspice` CLI is on `PATH`.
   - Otherwise run `scripts/ngspice_dll_runner.py`, which dynamically loads KiCad's bundled shared `ngspice` library via `NGSPICE_LIB`, `KICAD_BIN`, or `PATH`.
4. Compare primary vs cross-check metrics explicitly in a table (Delta `%`, root cause of any linear-vs-nonlinear discrepancy).

### Step C — Run Controlled Impedance Cross-Validation (When High-Speed / RF Present)
1. Load exact dielectric thickness, `Er`, `tan_d`, and copper thickness from `references/jlc_fab_profiles.yaml` (matching `spec/board_spec.yaml`).
2. Run a MATLAB `rfpcb` batch script (local `matlab -batch`, or optional `comsol_or_matlab_batch_run` when `cad` is enabled) to compute `Z0` / `Zdiff` vs trace width/spacing and export `.s2p`/`.s4p` Touchstone data if channel loss/TDR matters.
   - **Verified Gotcha (MATLAB RF Toolbox `txlineMicrostrip`)**:
     - `rf.internal.txline.microstrip` rejects `Thickness / Height > 0.1` (triggers on 1oz `0.035mm` copper over thin prepreg such as `7628` `0.2104mm` or `3313` `0.0994mm`).
     - Always pair `txlineMicrostrip` (capped at `t <= 0.1*h`) with thick-copper IPC-2141 / Wadell or 2.5D MoM `pcbStack`/`microstripLine` cross-check.
     - Confirm final width on the fab's live impedance calculator before tapeout.
3. Inspect `.s2p`/`.s4p` with `gemcad_analyze_touchstone` (when `cad` is enabled) or local Python/scikit-rf scripts, and lock the verified trace widths/spacings into `spec/board_spec.yaml` for KiCad netclasses.

## 3. Non-Negotiable Verification Hygiene
- **Zero fabricated physics**: Never invent ripple, phase margin, impedance, or thermal numbers without running a real solver.
- **Record exact assumptions**: State every modeled assumption (e.g., ideal switch vs RDS(on), ESR, ambient temperature, copper weight) and any residual gap requiring bench measurement on Rev A (oscilloscope ripple/Bode/thermal camera).
- **Pre-expansion empirical gate**: When an uncertain IC behavior or sensor frontend cannot be trusted from simplified SPICE models alone, validate on an EVB/breadboard before laying out the full PCB.

## Boundary & Stop Conditions

- **Out of boundary**: Simplified analytical/SPICE models cannot prove unmodeled parasitics, EMI/EMC compliance, switching ringing, or vendor silicon errata.
- **Forbidden wrong defaults**: Never invent ripple, phase margin, impedance, or thermal numbers without running a real solver, or trust single-engine `txlineMicrostrip` beyond `t/h <= 0.1`.
- **Fail-closed stop**: Stop and emit `[BLOCKED_MISSING_PREREQ]` / `PARTIAL / UNVERIFIED` only when a required local solver binary (`matlab`, `ngspice`, `z3`) or fab stackup profile is absent; do not block merely because optional `cad` plugin MCP tools are disabled. Flag board-level unknowns for Rev-A EVB/bench measurement.
