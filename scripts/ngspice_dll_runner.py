#!/usr/bin/env python3
"""Headless SPICE simulation runner using shared libngspice / KiCad ngspice.dll.

Cross-platform discovery order:
1. `--ngspice-lib <file>` or `--kicad-bin <dir>` CLI flag
2. `NGSPICE_LIB` or `KICAD_BIN` environment variable
3. Directory containing `kicad-cli` on `PATH`
4. System dynamic linker lookup (`ctypes.util.find_library("ngspice")`)

Supports .op, .dc, .ac, and .tran netlists and emits structured JSON metrics for
Z3 / MATLAB cross-validation.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import json
import math
import os
import shutil
import sys
from pathlib import Path
from typing import Any


class NgComplex(ctypes.Structure):
    _fields_ = [("cx_real", ctypes.c_double), ("cx_imag", ctypes.c_double)]


class VectorInfo(ctypes.Structure):
    _fields_ = [
        ("v_name", ctypes.c_char_p),
        ("v_type", ctypes.c_int),
        ("v_flags", ctypes.c_short),
        ("v_realdata", ctypes.POINTER(ctypes.c_double)),
        ("v_compdata", ctypes.POINTER(NgComplex)),
        ("v_length", ctypes.c_int),
    ]


SEND_CHAR_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
SEND_STAT_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p)
CTRL_EXIT_CB = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_int, ctypes.c_bool, ctypes.c_bool, ctypes.c_int, ctypes.c_void_p
)


def _lib_filenames() -> tuple[str, ...]:
    if sys.platform == "win32":
        return ("ngspice.dll",)
    if sys.platform == "darwin":
        return ("libngspice.dylib", "libngspice.0.dylib")
    return ("libngspice.so", "libngspice.so.0")


def find_ngspice_lib(
    explicit_lib: Path | None = None, explicit_bin_dir: Path | None = None
) -> Path | str:
    if explicit_lib:
        if explicit_lib.exists():
            return explicit_lib
        raise FileNotFoundError(f"Specified ngspice library not found: {explicit_lib}")

    env_lib = os.environ.get("NGSPICE_LIB")
    if env_lib and Path(env_lib).exists():
        return Path(env_lib)

    search_dirs: list[Path] = []
    if explicit_bin_dir:
        search_dirs.append(explicit_bin_dir)
    env_bin = os.environ.get("KICAD_BIN")
    if env_bin:
        search_dirs.append(Path(env_bin))
    cli = shutil.which("kicad-cli")
    if cli:
        cli_dir = Path(cli).resolve().parent
        search_dirs.append(cli_dir)
        search_dirs.append(cli_dir.parent / "Frameworks")
        search_dirs.append(cli_dir.parent / "lib")

    lib_names = _lib_filenames()
    for d in search_dirs:
        for name in lib_names:
            cand = d / name
            if cand.exists():
                return cand

    sys_lib = ctypes.util.find_library("ngspice")
    if sys_lib:
        return sys_lib

    raise FileNotFoundError(
        "Could not locate shared ngspice library. Set NGSPICE_LIB or KICAD_BIN, "
        "add kicad-cli to PATH, or pass --ngspice-lib / --kicad-bin."
    )


def extract_vector(dll: ctypes.CDLL, name: str) -> dict[str, Any] | None:
    ptr = dll.ngGet_Vec_Info(name.encode("utf-8"))
    if not ptr:
        return None
    info = ptr.contents
    length = int(info.v_length)
    if length <= 0:
        return None
    if info.v_compdata:
        reals = [info.v_compdata[i].cx_real for i in range(length)]
        imags = [info.v_compdata[i].cx_imag for i in range(length)]
        return {"name": name, "complex": True, "length": length, "real": reals, "imag": imags}
    if info.v_realdata:
        reals = [info.v_realdata[i] for i in range(length)]
        return {"name": name, "complex": False, "length": length, "real": reals}
    return None


def summarize_tran(time_vals: list[float], vals: list[float]) -> dict[str, Any]:
    n = len(vals)
    tail_start = max(0, int(n * 0.80))
    tail = vals[tail_start:]
    mean_tail = sum(tail) / len(tail)
    vmin_all, vmax_all = min(vals), max(vals)
    vmin_tail, vmax_tail = min(tail), max(tail)
    ripple_pp = vmax_tail - vmin_tail
    overshoot_pct = (
        ((vmax_all - mean_tail) / abs(mean_tail) * 100.0) if abs(mean_tail) > 1e-12 else None
    )
    return {
        "samples": n,
        "t_end_s": time_vals[-1],
        "final": vals[-1],
        "min": vmin_all,
        "max": vmax_all,
        "steady_mean": mean_tail,
        "steady_ripple_pp": ripple_pp,
        "overshoot_pct": overshoot_pct,
    }


def summarize_ac(freqs: list[float], reals: list[float], imags: list[float]) -> dict[str, Any]:
    mags = [math.hypot(r, im) for r, im in zip(reals, imags)]
    dbs = [20.0 * math.log10(max(m, 1e-30)) for m in mags]
    phases = [math.degrees(math.atan2(im, r)) for r, im in zip(reals, imags)]
    dc_db = dbs[0]
    peak_idx = max(range(len(dbs)), key=lambda i: dbs[i])

    # First -3dB crossing below DC gain
    f_3db = None
    target_db = dc_db - 3.0
    for i in range(1, len(dbs)):
        if dbs[i - 1] >= target_db >= dbs[i]:
            frac = (target_db - dbs[i - 1]) / (dbs[i] - dbs[i - 1] - 1e-30)
            f_3db = freqs[i - 1] + frac * (freqs[i] - freqs[i - 1])
            break

    # First 0dB crossing (useful for loop-gain Bode checks)
    f_0db = None
    phase_at_0db = None
    for i in range(1, len(dbs)):
        if dbs[i - 1] >= 0.0 >= dbs[i]:
            frac = (0.0 - dbs[i - 1]) / (dbs[i] - dbs[i - 1] - 1e-30)
            f_0db = freqs[i - 1] + frac * (freqs[i] - freqs[i - 1])
            phase_at_0db = phases[i - 1] + frac * (phases[i] - phases[i - 1])
            break

    return {
        "points": len(freqs),
        "f_start_hz": freqs[0],
        "f_stop_hz": freqs[-1],
        "dc_gain_db": dc_db,
        "peak_gain_db": dbs[peak_idx],
        "peak_freq_hz": freqs[peak_idx],
        "f_3db_hz": f_3db,
        "f_0db_hz": f_0db,
        "phase_at_0db_deg": phase_at_0db,
    }


def run_netlist(
    netlist_text: str,
    probes: list[str],
    ngspice_lib: Path | None = None,
    kicad_bin: Path | None = None,
) -> dict[str, Any]:
    lib_ref = find_ngspice_lib(explicit_lib=ngspice_lib, explicit_bin_dir=kicad_bin)
    if isinstance(lib_ref, Path) and hasattr(os, "add_dll_directory"):
        os.add_dll_directory(str(lib_ref.parent))

    dll = ctypes.CDLL(str(lib_ref))
    dll.ngSpice_Init.argtypes = [
        SEND_CHAR_CB,
        SEND_STAT_CB,
        CTRL_EXIT_CB,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    dll.ngSpice_Init.restype = ctypes.c_int
    dll.ngSpice_Circ.argtypes = [ctypes.POINTER(ctypes.c_char_p)]
    dll.ngSpice_Circ.restype = ctypes.c_int
    dll.ngSpice_Command.argtypes = [ctypes.c_char_p]
    dll.ngSpice_Command.restype = ctypes.c_int
    dll.ngGet_Vec_Info.argtypes = [ctypes.c_char_p]
    dll.ngGet_Vec_Info.restype = ctypes.POINTER(VectorInfo)

    logs: list[str] = []
    errors: list[str] = []

    @SEND_CHAR_CB
    def on_char(msg: bytes, ident: int, userdata: ctypes.c_void_p) -> int:
        text = msg.decode("utf-8", errors="replace")
        logs.append(text)
        if text.lower().startswith("stderr"):
            errors.append(text)
        return 0

    @SEND_STAT_CB
    def on_stat(msg: bytes, ident: int, userdata: ctypes.c_void_p) -> int:
        return 0

    @CTRL_EXIT_CB
    def on_exit(status: int, immediate: bool, quit_exit: bool, ident: int, userdata: ctypes.c_void_p) -> int:
        return status

    dll.ngSpice_Init(on_char, on_stat, on_exit, None, None, None, None)

    raw_lines = [line.rstrip("\r") for line in netlist_text.splitlines()]
    if not any(line.strip().lower() == ".end" for line in raw_lines):
        raw_lines.append(".end")

    c_lines = (ctypes.c_char_p * (len(raw_lines) + 1))()
    for i, line in enumerate(raw_lines):
        c_lines[i] = line.encode("utf-8")
    c_lines[len(raw_lines)] = None

    rc_circ = dll.ngSpice_Circ(c_lines)
    rc_run = dll.ngSpice_Command(b"run")

    time_vec = extract_vector(dll, "time")
    freq_vec = extract_vector(dll, "frequency")
    mode = "ac" if freq_vec else ("tran" if time_vec else "op_or_dc")

    probe_results: dict[str, Any] = {}
    for p in probes:
        # Accept either 'v(out)' or 'out'
        vec = extract_vector(dll, p)
        if vec is None and p.lower().startswith("v(") and p.endswith(")"):
            vec = extract_vector(dll, p[2:-1])
        if vec is None:
            probe_results[p] = {"found": False}
            continue

        if mode == "ac" and freq_vec and vec["complex"]:
            summary = summarize_ac(freq_vec["real"], vec["real"], vec["imag"])
        elif mode == "tran" and time_vec and not vec["complex"]:
            summary = summarize_tran(time_vec["real"], vec["real"])
        else:
            summary = {"samples": vec["length"], "value": vec["real"][-1]}
        probe_results[p] = {"found": True, "summary": summary}

    return {
        "status": "ok" if rc_circ == 0 and rc_run == 0 else "error",
        "ngspice_lib": str(lib_ref),
        "mode": mode,
        "rc_circ": rc_circ,
        "rc_run": rc_run,
        "probes": probe_results,
        "stderr_lines": errors[:20],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SPICE netlist headlessly via shared ngspice library")
    parser.add_argument("netlist", type=Path, help="Path to .cir/.sp SPICE netlist")
    parser.add_argument(
        "--probes",
        type=str,
        required=True,
        help="Comma-separated vector names to summarize, e.g. 'out,v(in)'",
    )
    parser.add_argument("--ngspice-lib", type=Path, default=None, help="Explicit path to ngspice shared library")
    parser.add_argument("--kicad-bin", type=Path, default=None, help="Directory containing KiCad ngspice library")
    parser.add_argument("--out-json", type=Path, default=None, help="Optional path to save JSON output")
    args = parser.parse_args()

    text = args.netlist.read_text(encoding="utf-8")
    probes = [p.strip() for p in args.probes.split(",") if p.strip()]
    res = run_netlist(text, probes, ngspice_lib=args.ngspice_lib, kicad_bin=args.kicad_bin)
    payload = json.dumps(res, indent=2, ensure_ascii=False)
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(payload, encoding="utf-8")
    print(payload)
    return 0 if res["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
