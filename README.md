# Hardware & PCB Pre-Design Engineering Plugin (`hardware-pcb-dev`)

A portable AI coding agent plugin (Agent Skills / Antigravity compatible) that brings first-principles architecture rigor, machine-readable SSOT constraints, multi-engine pre-schematic cross-verification, and automated KiCad audit gates to hardware and PCB engineering.

Zero machine-specific paths are hardcoded: all tools resolve via `PATH`, `KICAD_BIN`, `NGSPICE_LIB`, or CLI flags across Windows, Linux, and macOS.

## Included Skills & Rules

- `rules/AGENTS.md`: Always-on hardware pre-design rigor (Datasheet zero-hallucination anchoring, `Abstract → Prove → Cross-Validate → Draw`, fab-profile anchoring).
- `skills/hardware-architecture`: Physical domain orthogonality, SSOT YAML schemas (`board_spec`, `power_tree`, `pinmux`, `interfaces`), component derating policy, fab stackup baselines, BGA escape checks, and lightweight Hardware ADRs.
- `skills/pcb-cross-verification`: Multi-engine pre-schematic verification matrix pairing **Z3 SMT** (worst-case corners, power DAG, derating, pinmux) ↔ **MATLAB** (`rfpcb`/`control`/`simulink`/`signal`) ↔ **ngspice** (nonlinear `.ac`/`.tran`) ↔ **Touchstone SI/TDR** ↔ **TLA+** (power sequencing & fault latches).
- `skills/kicad-audit-gate`: KiCad CLI (`erc`/`drc`/netlist/BOM/3D render/`jobset`), custom `.kicad_dru` rule generation, SSOT anti-drift checks, DFM/DFT four-perspective review, and Rev-A bring-up planning.

## References & Portable Scripts

- `references/jlc_fab_profiles.yaml`: Default JLCPCB 2/4/6-layer stackup, dielectric constants, and fabrication design rules (extensible to any PCB fab).
- `references/derating_baseline.yaml`: Industrial component derating limits (MLCC, electrolytic/tantalum, resistors, inductors, MOSFETs, diodes/TVS, regulators, logic margins).
- `references/ssot_templates/`: Ready-to-copy starter YAML specifications.
- `scripts/extract_datasheet.py`: PyMuPDF (`fitz`) PDF datasheet indexer & table/pinout extractor with `#p<page>` anchors.
- `scripts/ssot_z3_check.py`: Deterministic power-tree DAG, recursive current/thermal headroom, derating, cross-domain IO back-feed, and pinmux/strapping verifier.
- `scripts/bga_fanout_check.py`: Pre-layout BGA/fine-pitch dogbone vs. via-in-pad escape corridor feasibility checker.
- `scripts/generate_kicad_dru.py`: Generates KiCad `(version 1)` `.kicad_dru` custom rules from `board_spec.yaml` + fab profile + verified impedance widths/gaps.
- `scripts/ngspice_dll_runner.py`: Headless SPICE runner dynamically loading shared `ngspice` (`ngspice.dll` / `libngspice.so` / `libngspice.dylib`).
- `scripts/kicad_audit.py`: Portable `kicad-cli` wrapper for ERC, DRC, netlist/BOM export, and 3D top/bottom PNG rendering.

## Prerequisites & Environment Variables

- **Python 3.10+** with `pyyaml` (required for SSOT/DRU/BGA scripts) and `PyMuPDF` (`fitz`, required for `extract_datasheet.py`).
- **KiCad 8/9/10+**: Add KiCad's `bin` directory to `PATH`, or export `KICAD_BIN=/path/to/kicad/bin` (and optionally `NGSPICE_LIB=/path/to/libngspice`).
- **Optional companion MCP servers / plugins**:
  - `z3_smt` (`formal-verification` plugin) for formal SMT worst-case corner proofs.
  - `cad` (`CAD and Simulation` / GemCAD plugin) for `comsol_or_matlab_batch_run`, `gemcad_power_and_spice_calc`, `gemcad_analyze_touchstone`, `kicad_pcb_and_drc`, and interactive 2D/3D viewport inspection.

## License

MIT — see [LICENSE](LICENSE).
