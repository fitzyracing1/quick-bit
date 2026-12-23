"""Command line: python -m quickbit {bench|demo|run|cache-info}"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import bitwrite
from .cache import AttemptCache
from .engine import fast_attempt, recover, run_task
from .solver import GreedyLockSolver, LockTask

ROOT = Path(__file__).resolve().parent.parent


def fmt_rate(bps: float) -> str:
    return f"{bps / 1e9:,.3f} Gbit/s"


def cmd_bench(args) -> int:
    data = bitwrite.run_benchmark(args.dram_mib)
    print(f"CPU: {data['cpu']}  (AVX2: {data['avx2']}, AVX-512F: {data['avx512f']})")
    for s in data["sizes"]:
        print(f"\n== {s['size_label']}: {s['bytes']:,} bytes = {s['bits']:,} bits, median of {s['reps']} runs")
        print(f"  {'method':22s} {'bits/s (median)':>18s} {'ns/bit':>12s}  verified")
        for m in s["methods"]:
            print(f"  {m['method']:22s} {fmt_rate(m['bits_per_s_median']):>18s} {m['ns_per_bit_median']:12.6g}  {m['verified']}")
        print(f"  fastest: {s['fastest_by_median']} ({fmt_rate(s['fastest_bits_per_s'])})")
    lat = data["latency"]
    print(f"\nSingle random bit RMW in L1: {lat[0]['single_bit_rmw_ns_per_write']:.3f} ns per bit write")
    print(f"Random 64-bit word store in L1: {lat[1]['word64_store_ns_per_store']:.3f} ns per store "
          f"({lat[1]['word64_store_ns_per_bit']:.4f} ns per bit)")
    mid, name, m = bitwrite.pick_winner(data)
    bitwrite._winner_cache = None
    print(f"\nCache write path (winner at cache-sized writes): {name} ({fmt_rate(m['bits_per_s_median'])})")
    print(f"Saved: {bitwrite.RESULTS}")
    return 0


def _show(label: str, out) -> None:
    print(f"-- {label}")
    for line in out.log:
        print("   " + line)
    print(f"   finished={out.finished} path={out.path} result={out.result!r} "
          f"fast_steps={out.fast_steps} recovery_steps={out.recovery_steps} "
          f"best_progress={out.best_progress:.2f}" + (f" reason={out.reason!r}" if out.reason and not out.finished else ""))


def cmd_demo(args) -> int:
    cache_dir = Path(args.cache_dir)
    if args.fresh and cache_dir.exists():
        for p in cache_dir.glob("cache.*"):
            p.unlink()
    solver = GreedyLockSolver()
    summary = {}

    print("Quick bit demo: deterministic local lock solver, no API key or network\n")
    cache = AttemptCache(cache_dir)
    print(f"cache write method: {bitwrite.winner()[1]}\n")

    # Case 1: fast attempt fails, whole-cache recovery finishes
    t1 = LockTask("quick-bit-demo-1", length=12)
    print(f"Case 1: task {t1.task_id!r}, {t1.length}-symbol lock, fast budget {args.fast_budget} steps")
    fast = fast_attempt(solver, t1, cache, args.fast_budget, t1.task_id)
    _show("fast attempt", fast)
    rec = recover(solver, t1, cache, args.recovery_budget, t1.task_id, fast)
    _show("system bot recovery", rec)
    summary["case1"] = {"fast_finished": fast.finished and fast.path == "fast" and False,
                        "recovery": rec.to_dict(), "secret": t1.secret,
                        "correct": rec.result == t1.secret}
    summary["case1"]["fast_finished"] = False if fast.reason else fast.finished
    print(f"   matches secret: {rec.result == t1.secret}\n")

    # Case 2: recovery budget too small -> honestly not finished
    t2 = LockTask("quick-bit-demo-2", length=12)
    print(f"Case 2: task {t2.task_id!r}, fast budget {args.fast_budget}, recovery budget only {args.small_budget}")
    out2 = run_task(solver, t2, cache, t2.task_id, args.fast_budget, args.small_budget)
    _show("fast + recovery with small budget", out2)
    summary["case2"] = out2.to_dict()
    print()

    # Case 3: fast path alone succeeds when given enough budget
    t3 = LockTask("quick-bit-demo-3", length=6)
    print(f"Case 3: task {t3.task_id!r}, 6-symbol lock, fast budget 200")
    out3 = fast_attempt(solver, t3, cache, 200, t3.task_id)
    _show("fast attempt", out3)
    summary["case3"] = out3.to_dict()
    print()

    comp = cache.compact()
    print(f"Compacted cache through {comp['method']}: {comp['records']} records, {comp['bytes']:,} bytes "
          f"({comp['bits']:,} bits) in {comp['seconds'] * 1e3:.3f} ms")
    n_before = len(cache)
    cache.close()

    # Restart: new process-like reload from disk
    cache2 = AttemptCache(cache_dir)
    print(f"\nRestart: reloaded {cache2.loaded_from_disk} records from disk "
          f"(corrupt lines skipped: {cache2.corrupt_lines})")
    t0 = time.perf_counter()
    again = fast_attempt(solver, t1, cache2, args.fast_budget, t1.task_id)
    dt = time.perf_counter() - t0
    _show("case 1 task after restart", again)
    print(f"   lookup took {dt * 1e6:.1f} us")
    summary["restart"] = {"records_reloaded": cache2.loaded_from_disk, "records_before_close": n_before,
                          "case1_after_restart": again.to_dict(), "lookup_us": dt * 1e6}
    summary["compact"] = comp
    cache2.close()
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "demo.json").write_text(json.dumps(summary, indent=2, default=str) + "\n")
    print(f"\nSaved: {ROOT / 'results' / 'demo.json'}")
    return 0


def cmd_cache_info(args) -> int:
    cache = AttemptCache(args.cache_dir)
    tasks = sorted(cache.by_task)
    print(f"{len(cache)} records, {len(tasks)} tasks, loaded {cache.loaded_from_disk} from disk")
    for t in tasks:
        recs = cache.all_for(t)
        fin = cache.finished_result(t)
        print(f"  {t}: {len(recs)} records, finished={fin is not None}"
              + (f", result={fin['result']!r}" if fin else ""))
    cache.close()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="quickbit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bench", help="benchmark bit-write methods")
    b.add_argument("--dram-mib", type=int, default=None)
    d = sub.add_parser("demo", help="run the recovery-cache demo")
    d.add_argument("--cache-dir", default=str(ROOT / "demo-cache"))
    d.add_argument("--fresh", action="store_true", default=True)
    d.add_argument("--fast-budget", type=int, default=40)
    d.add_argument("--recovery-budget", type=int, default=5000)
    d.add_argument("--small-budget", type=int, default=5)
    c = sub.add_parser("cache-info", help="show the persisted cache")
    c.add_argument("--cache-dir", default=str(ROOT / "demo-cache"))
    args = ap.parse_args(argv)
    return {"bench": cmd_bench, "demo": cmd_demo, "cache-info": cmd_cache_info}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
