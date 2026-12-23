# Quick bit

Quick bit has two parts:

1. **Quick bit, the fastest bit write.** A compiled C core benchmarks different software ways of writing bits on this machine. Every result is checked by reading the bits back. The method that wins on cache-sized writes becomes the write path for the cache.
2. **A recovery cache for AI work.** It stores every attempt and partial result while an AI tries to do a task. The normal path is a fast lookup. If the AI can't quite finish, a system bot goes through the whole cache, reuses the best partial progress, and keeps trying more slowly until the task is finished or a budget runs out.

Quick bit runs locally. It needs no API key, network, or paid model.

## Honest limits

- "Fastest bit write" here means the fastest way this machine's CPU and memory can write bits **in software**. It does not change how transistors store bits, and it does not let one cell hold more than 0 or 1.
- The benchmark measures writes into memory (RAM and CPU caches). Saving the cache to disk is limited by the filesystem and the disk, which are slower than memory.
- The demo "AI" is a deterministic local solver. It stands in for an AI so the behavior can be tested without an API key, network, or paid model. A real model can be plugged in through the solver interface.

## Machine

- CPU: Intel(R) Xeon(R) Processor (KVM guest), 8 vCPUs, AVX2 and AVX-512F/BW/VL
- Caches: L1d 48 KiB per core, L2 2 MiB per core, L3 320 MiB shared
- Compiler: gcc 14.2.0, `-O3 -march=native`

## Bit-write methods compared

| method | what it does |
|---|---|
| `bit_rmw_1bit` | one bit at a time: read the byte, change one bit, write the byte back |
| `word64_packed` | 64 bits packed per word, one 64-bit store per word (vectorization turned off with `#pragma GCC novector`) |
| `avx2_256bit` | 256-bit AVX2 vector stores |
| `avx512_512bit` | 512-bit AVX-512 vector stores |
| `avx2_nontemporal` | 256-bit streaming stores that bypass the cache |
| `avx512_nontemporal` | 512-bit streaming stores that bypass the cache |
| `libc_memcpy` | the C library's tuned copy |
| `rep_movsb` | the x86 repeated byte-copy instruction (ERMS) |
| `pack_unpacked_bits` | input is one bit per byte: pack 64 of them into a word, then store it |

Each method writes the same pseudo-random bit pattern. Afterwards every bit is read back and compared. The destination is cleared before each timed run.

## Measured results

### cache_record_4KiB: 4,096 bytes = 32,768 bits, median of 31 runs

| method | bits/s (median) | Gbit/s | ns/bit (median) | read-back verified |
|---|---:|---:|---:|---|
| bit_rmw_1bit | 813,506,000 | 0.814 | 1.22925 | True |
| word64_packed | 167,196,000,000 | 167.196 | 0.00598099 | True |
| avx2_256bit | 481,565,000,000 | 481.565 | 0.00207656 | True |
| avx512_512bit | 607,282,000,000 | 607.282 | 0.00164668 | True |
| avx2_nontemporal | 32,898,000,000 | 32.898 | 0.030397 | True |
| avx512_nontemporal | 28,126,400,000 | 28.126 | 0.0355538 | True |
| libc_memcpy | 537,166,000,000 | 537.166 | 0.00186162 | True |
| rep_movsb | 564,644,000,000 | 564.644 | 0.00177103 | True |
| pack_unpacked_bits | 4,235,220,000 | 4.235 | 0.236115 | True |

Fastest at this size: **avx512_512bit** (607.282 Gbit/s).

### L1_64KiB: 65,536 bytes = 524,288 bits, median of 31 runs

| method | bits/s (median) | Gbit/s | ns/bit (median) | read-back verified |
|---|---:|---:|---:|---|
| bit_rmw_1bit | 813,586,000 | 0.814 | 1.22913 | True |
| word64_packed | 140,220,000,000 | 140.220 | 0.00713163 | True |
| avx2_256bit | 222,438,000,000 | 222.438 | 0.00449563 | True |
| avx512_512bit | 237,450,000,000 | 237.450 | 0.00421141 | True |
| avx2_nontemporal | 60,794,100,000 | 60.794 | 0.016449 | True |
| avx512_nontemporal | 62,326,200,000 | 62.326 | 0.0160446 | True |
| libc_memcpy | 234,373,000,000 | 234.373 | 0.0042667 | True |
| rep_movsb | 234,893,000,000 | 234.893 | 0.00425726 | True |
| pack_unpacked_bits | 4,259,280,000 | 4.259 | 0.234781 | True |

Fastest at this size: **avx512_512bit** (237.450 Gbit/s).

### L2_256KiB: 262,144 bytes = 2,097,152 bits, median of 15 runs

| method | bits/s (median) | Gbit/s | ns/bit (median) | read-back verified |
|---|---:|---:|---:|---|
| bit_rmw_1bit | 808,473,000 | 0.808 | 1.2369 | True |
| word64_packed | 197,919,000,000 | 197.919 | 0.00505257 | True |
| avx2_256bit | 297,510,000,000 | 297.510 | 0.00336123 | True |
| avx512_512bit | 303,143,000,000 | 303.143 | 0.00329878 | True |
| avx2_nontemporal | 65,262,700,000 | 65.263 | 0.0153227 | True |
| avx512_nontemporal | 65,952,300,000 | 65.952 | 0.0151625 | True |
| libc_memcpy | 309,680,000,000 | 309.680 | 0.00322914 | True |
| rep_movsb | 307,907,000,000 | 307.907 | 0.00324774 | True |
| pack_unpacked_bits | 4,178,570,000 | 4.179 | 0.239316 | True |

Fastest at this size: **libc_memcpy** (309.680 Gbit/s).

### L3_64MiB: 67,108,864 bytes = 536,870,912 bits, median of 7 runs

| method | bits/s (median) | Gbit/s | ns/bit (median) | read-back verified |
|---|---:|---:|---:|---|
| bit_rmw_1bit | 773,480,000 | 0.773 | 1.29286 | True |
| word64_packed | 111,301,000,000 | 111.301 | 0.00898462 | True |
| avx2_256bit | 112,860,000,000 | 112.860 | 0.00886057 | True |
| avx512_512bit | 113,142,000,000 | 113.142 | 0.00883842 | True |
| avx2_nontemporal | 129,260,000,000 | 129.260 | 0.00773632 | True |
| avx512_nontemporal | 119,878,000,000 | 119.878 | 0.00834182 | True |
| libc_memcpy | 113,252,000,000 | 113.252 | 0.00882984 | True |
| rep_movsb | 111,976,000,000 | 111.976 | 0.00893046 | True |
| pack_unpacked_bits | 3,625,630,000 | 3.626 | 0.275814 | True |

Fastest at this size: **avx2_nontemporal** (129.260 Gbit/s).

### DRAM_512MiB: 536,870,912 bytes = 4,294,967,296 bits, median of 7 runs

| method | bits/s (median) | Gbit/s | ns/bit (median) | read-back verified |
|---|---:|---:|---:|---|
| bit_rmw_1bit | 773,481,000 | 0.773 | 1.29286 | True |
| word64_packed | 51,234,400,000 | 51.234 | 0.0195181 | True |
| avx2_256bit | 65,803,000,000 | 65.803 | 0.0151969 | True |
| avx512_512bit | 67,841,200,000 | 67.841 | 0.0147403 | True |
| avx2_nontemporal | 84,337,100,000 | 84.337 | 0.0118572 | True |
| avx512_nontemporal | 87,274,800,000 | 87.275 | 0.0114581 | True |
| libc_memcpy | 91,935,100,000 | 91.935 | 0.0108772 | True |
| rep_movsb | 62,647,200,000 | 62.647 | 0.0159624 | True |
| pack_unpacked_bits | 3,698,200,000 | 3.698 | 0.270402 | True |

Fastest at this size: **libc_memcpy** (91.935 Gbit/s).

Single-bit latency (random positions inside a 4 KiB L1-resident buffer, 20,000,000 writes): one bit read-modify-write 0.945 ns per bit write; one 64-bit word store 0.635 ns per store = 0.0099 ns per bit.

What the numbers show:

- Writing one bit at a time with read-modify-write is by far the slowest, at about 0.8 Gbit/s.
- The fastest method depends on the size. For small, cache-sized writes (4 KiB and 64 KiB), 512-bit AVX-512 stores won. At 64 MiB (inside L3), streaming stores won. At 512 MiB (in DRAM), libc memcpy won, and streaming stores came second.
- Results vary a little between runs. Methods that are close can swap places. For example, in earlier runs `rep_movsb` edged out AVX-512 at 64 KiB.
- The cache picks its write method from the 4 KiB result, because cache snapshots are small. In the saved run that method is `avx512_512bit`.

## Recovery cache behavior

- **Fast path.** If the task already has a finished result in the cache, it is returned right away. Otherwise the solver tries greedily with a small step budget. Every attempt, partial or dead end, is recorded in the cache.
- **System bot recovery.** If the fast path doesn't finish, the bot reads every cached record for the task. It collects the known dead ends and picks the partial state with the most progress. From there it continues with depth-first search and backtracking. It skips cached dead ends and writes every new attempt back to the cache.
- **Budget.** If the recovery budget runs out, the result says `finished=False` and gives the reason "recovery budget exhausted before finishing". It never reports success falsely.
- **Persistence.** Each record is appended to a journal, and each line carries a CRC32 checksum. Compaction rewrites the whole cache as a snapshot through the winning bit-write method, using a temp file, fsync, and rename. On load, corrupt lines and a torn final line are skipped.
- **Pluggable solver.** A solver provides `initial_state`, `expand`, `check`, `progress`, and `key`. The tests include a second solver (a counter) to show this.

### Demo output (saved in `results/demo.txt`)

```
Quick bit demo: deterministic local lock solver, no API key or network

cache write method: avx512_512bit

Case 1: task 'quick-bit-demo-1', 12-symbol lock, fast budget 40 steps
-- fast attempt
   fast path stuck at '929453' after 40 steps
   fast path stopped at '929453' (progress 0.50)
   finished=False path=fast result=None fast_steps=40 recovery_steps=0 best_progress=0.50 reason='fast path did not finish'
-- system bot recovery
   fast path stuck at '929453' after 40 steps
   fast path stopped at '929453' (progress 0.50)
   recovery scanned 41 cached records, 34 known dead ends; resuming from '929453'
   recovery finished after 29 slow steps
   finished=True path=recovery result='929453627152' fast_steps=40 recovery_steps=29 best_progress=1.00
   matches secret: True

Case 2: task 'quick-bit-demo-2', fast budget 40, recovery budget only 5
-- fast + recovery with small budget
   fast path stuck at '732200172' after 40 steps
   fast path stopped at '732200172' (progress 0.75)
   recovery scanned 41 cached records, 31 known dead ends; resuming from '732200172'
   recovery did NOT finish: recovery budget exhausted before finishing (5 slow steps)
   finished=False path=recovery result=None fast_steps=40 recovery_steps=5 best_progress=0.75 reason='recovery budget exhausted before finishing'

Case 3: task 'quick-bit-demo-3', 6-symbol lock, fast budget 200
-- fast attempt
   fast path finished the task
   finished=True path=fast result='062619' fast_steps=30 recovery_steps=0 best_progress=1.00

Compacted cache through avx512_512bit: 142 records, 30,217 bytes (241,736 bits) in 0.687 ms

Restart: reloaded 142 records from disk (corrupt lines skipped: 0)
-- case 1 task after restart
   fast lookup: finished result already in cache
   finished=True path=cache-hit result='929453627152' fast_steps=0 recovery_steps=0 best_progress=1.00
   lookup took 5.8 us

Saved: /workspace/quick-bit/results/demo.json
```

## Commands

```sh
cd /workspace/quick-bit
./build.sh                      # builds quickbit_bench and libquickbit.so (make is not installed here; a Makefile is included for systems that have it)
python3 -m quickbit bench       # benchmark, saves results/benchmark.json
python3 -m quickbit demo        # recovery-cache demo, saves results/demo.json
python3 -m quickbit cache-info  # show the persisted demo cache
python3 -m unittest discover -s tests -v
```

## Files

- `src/quickbit_bench.c`: bit-write methods, benchmark, and `qb_write` / `qb_write_file` for the cache
- `quickbit/bitwrite.py`: ctypes bindings and winner selection
- `quickbit/cache.py`: persistent attempt cache
- `quickbit/engine.py`: fast path and system bot recovery
- `quickbit/solver.py`: solver interface and deterministic demo lock solver
- `quickbit/__main__.py`: command line
- `tests/test_quickbit.py`: tests
- `results/`: saved benchmark and demo output
