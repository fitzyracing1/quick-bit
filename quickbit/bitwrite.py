"""Bindings to the compiled bit-write core (libquickbit.so)."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "libquickbit.so"
BENCH_BIN = ROOT / "quickbit_bench"
RESULTS = ROOT / "results" / "benchmark.json"

# Must match the order of the methods[] table in src/quickbit_bench.c
METHODS = {
    0: "bit_rmw_1bit",
    1: "word64_packed",
    2: "avx2_256bit",
    3: "avx512_512bit",
    4: "avx2_nontemporal",
    5: "avx512_nontemporal",
    6: "libc_memcpy",
    7: "rep_movsb",
    8: "pack_unpacked_bits",
}
NAME_TO_ID = {v: k for k, v in METHODS.items()}


def build() -> None:
    subprocess.run(["make", "-C", str(ROOT), "build"], check=True, capture_output=True)


def _lib():
    if not LIB.exists():
        build()
    lib = ctypes.CDLL(str(LIB))
    lib.qb_write.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
    lib.qb_write.restype = None
    lib.qb_write_file.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
    lib.qb_write_file.restype = ctypes.c_long
    return lib


def run_benchmark(dram_mib: int | None = None) -> dict:
    if not BENCH_BIN.exists():
        build()
    args = [str(BENCH_BIN)] + ([str(dram_mib)] if dram_mib else [])
    out = subprocess.run(args, check=True, capture_output=True, text=True).stdout
    data = json.loads(out)
    RESULTS.parent.mkdir(exist_ok=True)
    RESULTS.write_text(json.dumps(data, indent=2) + "\n")
    return data


def load_benchmark() -> dict | None:
    if RESULTS.exists():
        return json.loads(RESULTS.read_text())
    return None


def pick_winner(data: dict) -> tuple[int, str, dict]:
    """Pick the write method for the cache.

    Cache snapshots are small (KiB to a few MiB), so the winner is chosen from the
    typical snapshot size (cache_record_4KiB). Only methods that read back verified and that copy
    packed bytes qualify (the unpacked packer reads a different input layout).
    """
    sizes = {s["size_label"]: s for s in data["sizes"]}
    target = sizes.get("cache_record_4KiB") or sizes.get("L2_256KiB") or data["sizes"][0]
    best = None
    for m in target["methods"]:
        if not m["verified"] or m["method"] == "pack_unpacked_bits":
            continue
        if best is None or m["bits_per_s_median"] > best["bits_per_s_median"]:
            best = m
    return NAME_TO_ID[best["method"]], best["method"], best


_winner_cache: tuple[int, str] | None = None


def winner() -> tuple[int, str]:
    global _winner_cache
    if _winner_cache is None:
        data = load_benchmark() or run_benchmark()
        mid, name, _ = pick_winner(data)
        _winner_cache = (mid, name)
    return _winner_cache


def copy_bytes(data: bytes, method: int) -> bytes:
    lib = _lib()
    buf = ctypes.create_string_buffer(len(data) + 64)
    lib.qb_write(buf, data, len(data), method)
    return buf.raw[: len(data)]


def write_file_atomic(path: os.PathLike | str, data: bytes, method: int | None = None) -> int:
    """Write data to path via the chosen bit-write method, atomically (tmp + rename + fsync dir)."""
    if method is None:
        method = winner()[0]
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    lib = _lib()
    n = lib.qb_write_file(str(tmp).encode(), data, len(data), method)
    if n != len(data):
        raise OSError(f"qb_write_file failed for {tmp}")
    fd = os.open(tmp, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    dfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
    return n
