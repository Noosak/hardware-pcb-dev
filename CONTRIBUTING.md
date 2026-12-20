# Contributing & Update Discipline (`hardware-pcb-dev`)

Keep every hardware verification script, reference profile, and rule portable, deterministic, and free of machine-local assumptions:

1. **Script-First Over Prose Accretion**:
   - Encode mechanically checkable electrical, SSOT, DRC, and geometry rules directly in `scripts/` (such as `scripts/ssot_z3_check.py`, `scripts/generate_kicad_dru.py`, and `scripts/bga_fanout_check.py`) with regression tests in `tests/test_hardware_pcb_dev.py` instead of duplicating prose.
2. **Anti-Bloat, On-Demand Loading & Line-Ending Ceilings**:
   - Keep this domain plugin at `0 B` always-on rules (no `rules/*.md`; place domain rules in on-demand `skills/*/SKILL.md`).
   - Keep every `.md` line under `600` chars and every `.py` file under `800` lines.
   - Keep strict LF (`\n`, zero `\r`) line endings across `.md`, `.py`, `.sh`, `.ps1`, `.json`, `.toml`, `.yaml`, `.yml`, `.gitignore`, `LICENSE`, and `.githooks/*`.
3. **Portability & Zero Coupling**:
   - Never introduce project-specific identifiers, local drive or user paths, credentials, LAN IPs, or OS/EDA-version wrapper assumptions into rules, skills, references, scripts, or tests.
4. **Fail-Closed Verification Gate & Pre-Commit Hook**:
   - Enable the tracked hook once after cloning:
     `python -B scripts/verify_plugin.py --install-hooks`
   - Run `python -B scripts/verify_plugin.py` cleanly (`VERIFY PASSED`, `0` skipped tests, `0` decoupling/sanitization findings) before committing or pushing.
