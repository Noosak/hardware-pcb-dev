#!/usr/bin/env python3
"""Fail-closed plugin verification wrapper for `hardware-pcb-dev`."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
_SHARED_DIR = REPO_ROOT.parent / "scripts"


def _load_shared():
    if (_SHARED_DIR / "_plugin_verifier.py").is_file():
        if str(_SHARED_DIR) not in sys.path:
            sys.path.insert(0, str(_SHARED_DIR))
        import _plugin_verifier  # noqa: E402

        return _plugin_verifier
    return None


def check_repo_budgets(root: Path) -> list[str]:
    """Exported for tests/test_hardware_pcb_dev.py."""
    shared = _load_shared()
    if shared is not None:
        return shared.check_repo(root, allow_rules_agents_md=False)
    errors: list[str] = []
    if (root / "rules").is_dir() and list((root / "rules").glob("*.md")):
        errors.append("domain plugin must not contain always-on rules/*.md")
    for req in ("README.md", "CONTRIBUTING.md", ".githooks/pre-commit"):
        if not (root / req).is_file():
            errors.append(f"missing {req}")
    return errors


def main() -> int:
    shared = _load_shared()
    if shared is not None:
        return shared.run_verification(REPO_ROOT, allow_rules_agents_md=False)

    if "--install-hooks" in sys.argv[1:]:
        return subprocess.run(
            ["git", "-C", str(REPO_ROOT), "config", "core.hooksPath", ".githooks"], check=False
        ).returncode
    errs = check_repo_budgets(REPO_ROOT)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 2
    tp = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(REPO_ROOT / "tests"), "-v"],
        cwd=str(REPO_ROOT), check=False,
    )
    if tp.returncode != 0:
        return tp.returncode
    print("VERIFY PARTIAL / UNVERIFIED (hardware-pcb-dev standalone mode)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
