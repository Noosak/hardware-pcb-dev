---
name: hardware-architecture
description: "First-principles hardware and PCB pre-design architecture methodology: physical domain orthogonality, SSOT YAML specifications (board_spec, power_tree, pinmux, interfaces), Datasheet PDF zero-hallucination anchoring, component derating policy, JLC fab profiles, and lightweight hardware ADRs. Use before drawing schematics or laying out a PCB."
---

# Hardware & PCB Pre-Design Architecture

Apply the same boundary purity and pre-implementation discipline as `systems-architecture` before touching schematic capture or PCB routing. Fixing a hardware architecture flaw in YAML/math costs minutes; fixing it after tapeout costs fabrication lead time and rework.

## 1. First-Principles Hardware Modularity

- **Single core design goal per subcircuit**: Partition every board into explicit functional blocks (Power Input & Protection, Power Tree/Conversion, Clock & Reset, Core Compute/MCU/FPGA, Analog Front-End/Sensing, Power Drive/Actuation, External IO & ESD/Isolation).
- **Zero-leakage electrical contracts**: Adjacent blocks communicate only across declared interface contracts: voltage rail (min/nom/max), peak/continuous current, logic standard (`V_OH/V_OL/V_IH/V_IL`), slew/impedance, isolation rating, and ground reference. Never allow switching noise, ground bounce, droop, or IO clamp back-feeding to leak across blocks.
- **Orthogonal return planes**: Separate **Power/Hot-Loop return**, **High-Speed Digital return**, **Low-Noise Analog return**, **Isolated domain**, and **Chassis/ESD discharge** paths. Never route noisy power or switching return currents through analog reference paths.
- **Fix physical defects in their owning hardware block**: Solve ripple in the converter/LC stage, overshoot at the driver termination, and ADC aliasing in the analog anti-alias filter — never deform firmware to mask a broken electrical boundary.

## 2. Mandatory Pre-Schematic SSOT (`spec/`)

Before opening KiCad Schematic Editor, create and freeze four machine-readable SSOT files inside the project's `spec/` directory (templates in `references/ssot_templates/`):

1. `spec/board_spec.yaml`:
   - Target fab profile (`references/jlc_fab_profiles.yaml`, default `jlc_4l_7628_1p6mm` or `jlc_4l_3313_1p6mm` for 4-layer, `jlc_2l_1p6mm` for 2-layer, `jlc_6l_3313_1p6mm` for 6-layer).
   - Ambient temperature, enclosure/thermal envelope, mechanical dimensions, mounting/keepout constraints, and derating overrides (default: `references/derating_baseline.yaml`).
   - High-density IC fanout zones (`fanout_zones`) and controlled impedance netclasses (`impedance_targets`).
     - For any BGA or fine-pitch package, run `scripts/bga_fanout_check.py --pitch-mm <P>` BEFORE freezing layer count so dogbone vs. via-in-pad (JLC 4L vs 6L) is settled upfront.
   - Cross-domain clearances (`clearance_rules`) and length/skew budgets (`length_matching`).
2. `spec/power_tree.yaml`:
   - Strictly acyclic DAG of all power rails (`root` input -> protection -> converters -> downstream loads).
   - Every rail declares `v_nom`, `v_min`, `v_max`, `i_limit_min_a`, `topology` (`buck`/`boost`/`ldo`/`source`), `efficiency_min`, `r_theta_ja`, and datasheet anchor.
   - Every load declares `rail`, `i_typ_a`, `i_peak_a`, `domain`, and power-sequence group.
3. `spec/pinmux.yaml`:
   - MCU/SoC/FPGA pin assignments, alternate functions, pull-up/pull-down resistors, boot/strapping pin constraints (`boot_safe_state`), DMA/timer/ADC channel ownership, and firmware symbol name (anchors directly to `pins.h` or Devicetree `.overlay`).
4. `spec/interfaces.yaml`:
   - Every inter-block or external signal bus (SPI, I2C, UART, USB, CAN, SWD, ADC, PWM, Gate Drive) with source rail, sink rail, logic thresholds (`v_oh_min`, `v_ol_max`, `v_ih_max`, `v_il_min`), pull-ups, series termination, impedance target (`50Ω`/`90Ω`/`100Ω`), and ESD/isolation strategy.

## 3. Datasheet Zero-Hallucination Workflow

1. Place official vendor PDFs under `docs/datasheets/`.
2. Run `scripts/extract_datasheet.py <pdf> --out-dir docs/datasheets/extracted/` to extract table of contents, pinout pages, Absolute Maximum Ratings, Recommended Operating Conditions, and feedback/strapping notes with exact `#p<page>` anchors.
3. Cite `datasheets/<part>.pdf#p<N>` in `spec/*.yaml` and Hardware ADRs. Any parameter lacking a local PDF anchor MUST be marked `[Datasheet Unverified]` and resolved before schematic sign-off.

## 4. Lightweight Hardware ADR

For major irreversible forks (2L vs 4L/6L stackup, Buck vs LDO, isolated vs non-isolated, MCU/SoC selection, connector/power-input protection topology), record a concise ADR under `docs/adr/`:
1. **Context & physical constraints** (size, thermal, EMI, BOM cost, JLC fab capability)
2. **Options considered** (at least 2 concrete topologies)
3. **Decision & rationale** (first principles + measured/simulated numbers)
4. **Invariants & verification plan** (which Z3, MATLAB, ngspice, or TLA+ checks prove the decision holds)
5. **Tradeoffs & bring-up test hooks** (0Ω isolation jumpers, test points, current-sense shunts needed for safe rev-A bring-up)

## 5. Handoff to Verification

Once `spec/*.yaml` and core datasheets are frozen, proceed directly to **`pcb-cross-verification`** before drawing full schematics.

## Boundary & Stop Conditions

- **Out of boundary**: Pre-design YAML architecture does not replace SPICE/EM simulation, KiCad ERC/DRC, thermal imaging, or bench bring-up measurements.
- **Forbidden wrong defaults**: Never recall IC pin numbers, Abs-Max ratings, `V_FB` references, strapping polarity, or package pad dimensions from memory.
- **Fail-closed stop**: Tag any parameter lacking a local `datasheets/<part>.pdf#p<page>` anchor as `[Datasheet Unverified]` / `[BLOCKED_SPEC_UNANCHORED]` and halt schematic pin assignment until verified.
