#!/usr/bin/env python3
"""Fail-closed plugin verification gate and Git hook installer for `hardware-pcb-dev`.

Usage:
    python scripts/verify_plugin.py
    python scripts/verify_plugin.py --install-hooks
    python scripts/verify_plugin.py --skip-external-sanitize
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
AGENTS_MAX_BYTES = 5800
AGENTS_MAX_LINE_CHARS = 400
MD_MAX_LINE_CHARS = 600
PY_MAX_LINES = 800
LF_REQUIRED_SUFFIXES = {
    ".md",
    ".py",
    ".sh",
    ".ps1",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".gitignore",
}
LF_REQUIRED_NAMES = {"LICENSE", ".gitignore", "pre-commit"}


def _repo_files(root: Path) -> list[Path]:
    probe = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if probe.returncode == 0:
        out: list[Path] = []
        for rel_b in probe.stdout.split(b"\x00"):
            if not rel_b:
                continue
            p = root / rel_b.decode("utf-8", errors="surrogateescape")
            if p.is_file():
                out.append(p)
        return sorted(out)

    return sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts
    )


BOUNDARY_HEADING = "## Boundary & Stop Conditions"
BOUNDARY_STOP_TOKENS = (
    "[OUT_OF_BOUNDARY]",
    "[BLOCKED_SPEC_UNANCHORED]",
    "[BLOCKED_MISSING_PREREQ]",
    "[ESCALATE_TO_PLANNER]",
    "PARTIAL / UNVERIFIED",
)


def _check_boundary_section(skill_md: Path, rel: str) -> list[str]:
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    errs: list[str] = []
    if BOUNDARY_HEADING not in text:
        errs.append(f"missing '{BOUNDARY_HEADING}' section in {rel}")
    elif not any(tok in text for tok in BOUNDARY_STOP_TOKENS):
        errs.append(f"missing canonical stop token in {rel}")
    return errs


def check_repo_budgets(root: Path) -> list[str]:
    errors: list[str] = []
    agents_path = root / "rules" / "AGENTS.md"
    if not agents_path.is_file():
        errors.append("missing rules/AGENTS.md")
    else:
        raw_agents = agents_path.read_bytes()
        if len(raw_agents) >= AGENTS_MAX_BYTES:
            errors.append(f"rules/AGENTS.md size {len(raw_agents)} >= {AGENTS_MAX_BYTES} B")
        agents_lines = raw_agents.decode("utf-8", errors="replace").splitlines()
        max_ag = max((len(line) for line in agents_lines), default=0)
        if max_ag >= AGENTS_MAX_LINE_CHARS:
            errors.append(f"rules/AGENTS.md max line {max_ag} >= {AGENTS_MAX_LINE_CHARS} chars")

    for item in _repo_files(root):
        rel = item.relative_to(root).as_posix()
        suffix = item.suffix.lower()
        check_lf = (
            suffix in LF_REQUIRED_SUFFIXES
            or item.name in LF_REQUIRED_NAMES
            or ".githooks/" in f"/{rel}"
        )
        if check_lf:
            raw = item.read_bytes()
            if b"\r" in raw:
                errors.append(f"CR line ending found in {rel}")

        if suffix == ".md":
            lines = item.read_text(encoding="utf-8", errors="replace").splitlines()
            for lineno, line in enumerate(lines, 1):
                if len(line) >= MD_MAX_LINE_CHARS:
                    errors.append(
                        f"Markdown line too long ({len(line)} >= {MD_MAX_LINE_CHARS}): {rel}:{lineno}"
                    )
        elif suffix == ".py":
            line_count = len(item.read_text(encoding="utf-8", errors="replace").splitlines())
            if line_count >= PY_MAX_LINES:
                errors.append(f"Python file too large ({line_count} >= {PY_MAX_LINES} lines): {rel}")

    skills_dir = root / "skills"
    if skills_dir.is_dir():
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            rel = skill_md.relative_to(root).as_posix()
            errors.extend(_check_boundary_section(skill_md, rel))

    if not (root / "CONTRIBUTING.md").is_file():
        errors.append("missing CONTRIBUTING.md")
    if not (root / ".githooks" / "pre-commit").is_file():
        errors.append("missing .githooks/pre-commit")
    return errors


def find_preflight_script(root: Path) -> Path | None:
    env_path = os.environ.get("PREFLIGHT_SANITIZE_PY", "").strip()
    if env_path and Path(env_path).is_file():
        return Path(env_path)
    sibling = root.parent / "formal-verification" / "scripts" / "preflight_sanitize.py"
    if sibling.is_file():
        return sibling
    return None


def install_hooks(root: Path) -> int:
    proc = subprocess.run(
        ["git", "-C", str(root), "config", "core.hooksPath", ".githooks"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        print(f"ERROR: git config core.hooksPath failed: {proc.stderr.strip()}", file=sys.stderr)
        return proc.returncode
    print(f"Configured git core.hooksPath=.githooks for {root}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify budgets, tests, and sanitization for hardware-pcb-dev."
    )
    parser.add_argument(
        "--install-hooks",
        action="store_true",
        help="Set git core.hooksPath=.githooks and exit",
    )
    parser.add_argument(
        "--skip-external-sanitize",
        action="store_true",
        help="Allow running standalone without sibling formal-verification preflight_sanitize.py",
    )
    args = parser.parse_args()

    if args.install_hooks:
        return install_hooks(REPO_ROOT)

    budget_errors = check_repo_budgets(REPO_ROOT)
    if budget_errors:
        print("VERIFY FAILED (budget/LF errors):", file=sys.stderr)
        for err in budget_errors:
            print(f"  - {err}", file=sys.stderr)
        return 2

    test_proc = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(REPO_ROOT / "tests"), "-v"],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    print(test_proc.stdout, end="")
    if test_proc.returncode != 0 or "skipped=" in test_proc.stdout:
        print("VERIFY FAILED (unit tests failed or skipped)", file=sys.stderr)
        return 2

    preflight = find_preflight_script(REPO_ROOT)
    if preflight is None:
        if args.skip_external_sanitize:
            print("VERIFY PARTIAL / UNVERIFIED (external preflight_sanitize skipped)")
            return 0
        print(
            "ERROR: preflight_sanitize.py not found in ../formal-verification/scripts or PREFLIGHT_SANITIZE_PY",
            file=sys.stderr,
        )
        return 2

    san_proc = subprocess.run(
        [sys.executable, "-B", str(preflight), "--root", str(REPO_ROOT), "--check-skill-decoupling"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    print(san_proc.stdout, end="")
    if san_proc.returncode != 0:
        print("VERIFY FAILED (preflight_sanitize rejected repo)", file=sys.stderr)
        return san_proc.returncode

    print("VERIFY PASSED (hardware-pcb-dev: budgets, unit tests, and decoupling checks clean)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
