import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quickbit import bitwrite  # noqa: E402
from quickbit.cache import AttemptCache  # noqa: E402
from quickbit.engine import fast_attempt, recover, run_task  # noqa: E402
from quickbit.solver import GreedyLockSolver, LockTask  # noqa: E402


class BitWriteTests(unittest.TestCase):
    def test_every_method_roundtrips_unaligned(self):
        for n in (0, 1, 7, 63, 65, 4096, 100003):
            data = os.urandom(n)
            for m in range(8):
                self.assertEqual(bitwrite.copy_bytes(b"x" + data, m)[1:], data, (n, m))
                self.assertEqual(bitwrite.copy_bytes(data, m), data, (n, m))

    def test_benchmark_runs_and_verifies(self):
        out = subprocess.run([str(ROOT / "quickbit_bench"), "64"], check=True,
                             capture_output=True, text=True).stdout
        d = json.loads(out)
        self.assertTrue(d["cpu"])
        names = set()
        for s in d["sizes"]:
            for m in s["methods"]:
                names.add(m["method"])
                self.assertTrue(m["verified"], m)
                self.assertEqual(m["bad_bits"], 0)
                self.assertGreater(m["bits_per_s_median"], 0)
        for required in ("bit_rmw_1bit", "word64_packed", "avx2_256bit", "avx512_512bit",
                         "avx512_nontemporal"):
            self.assertIn(required, names)


class CacheTests(unittest.TestCase):
    def test_persist_across_restart(self):
        with tempfile.TemporaryDirectory() as d:
            c = AttemptCache(d, write_method=3)
            c.put("t", "a", "a", "partial", 0.1)
            c.put("t", "b", "b", "dead", 0.0)
            c.close()
            c2 = AttemptCache(d, write_method=3)
            self.assertEqual(len(c2), 2)
            self.assertEqual(c2.lookup("t", "a")["status"], "partial")
            c2.compact()
            c2.put("t", "c", "c", "success", 1.0, result="c")
            c2.close()
            c3 = AttemptCache(d, write_method=3)
            self.assertEqual(len(c3), 3)
            self.assertEqual(c3.finished_result("t")["result"], "c")
            c3.close()

    def test_corrupt_and_torn_lines_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            c = AttemptCache(d, write_method=3)
            c.put("t", "a", "a", "partial")
            c.close()
            with open(Path(d) / "cache.journal", "ab") as f:
                f.write(b'{"crc":1,"rec":{"task":"t"}}\n')
                f.write(b'{"crc":2,"rec":{"tor')
            c2 = AttemptCache(d, write_method=3)
            self.assertEqual(len(c2), 1)
            self.assertEqual(c2.corrupt_lines, 1)
            self.assertTrue(c2.truncated_tail)
            c2.put("t", "b", "b", "dead")
            c2.close()
            c3 = AttemptCache(d, write_method=3)
            self.assertEqual(len(c3), 2)
            c3.close()


class RecoveryTests(unittest.TestCase):
    def test_fast_fails_then_recovery_finishes_from_partial(self):
        with tempfile.TemporaryDirectory() as d:
            c = AttemptCache(d, write_method=3)
            s = GreedyLockSolver()
            task = LockTask("quick-bit-demo-1", length=12)
            fast = fast_attempt(s, task, c, 40, task.task_id)
            self.assertFalse(fast.finished)
            self.assertGreater(fast.best_progress, 0.0)
            self.assertLess(fast.best_progress, 1.0)
            rec = recover(s, task, c, 5000, task.task_id, fast)
            self.assertTrue(rec.finished)
            self.assertEqual(rec.result, task.secret)
            self.assertEqual(rec.path, "recovery")
            self.assertGreater(rec.cache_records_scanned, 0)
            self.assertNotEqual(rec.resumed_from, "")  # reused partial progress
            self.assertTrue(any(r["source"] == "recovery" for r in c.all_for(task.task_id)))
            c.close()
            # restart: finished result comes straight from the persisted cache
            c2 = AttemptCache(d, write_method=3)
            again = fast_attempt(s, task, c2, 40, task.task_id)
            self.assertTrue(again.finished)
            self.assertEqual(again.path, "cache-hit")
            self.assertEqual(again.result, task.secret)
            c2.close()

    def test_budget_exhausted_reports_not_finished(self):
        with tempfile.TemporaryDirectory() as d:
            c = AttemptCache(d, write_method=3)
            s = GreedyLockSolver()
            task = LockTask("quick-bit-demo-2", length=12)
            out = run_task(s, task, c, task.task_id, 40, 5)
            self.assertFalse(out.finished)
            self.assertIsNone(out.result)
            self.assertIn("budget exhausted", out.reason)
            self.assertIsNone(c.finished_result(task.task_id))
            c.close()

    def test_recovery_resumes_after_restart(self):
        with tempfile.TemporaryDirectory() as d:
            s = GreedyLockSolver()
            task = LockTask("quick-bit-demo-2", length=12)
            c = AttemptCache(d, write_method=3)
            out = run_task(s, task, c, task.task_id, 40, 5)
            self.assertFalse(out.finished)
            c.close()
            c2 = AttemptCache(d, write_method=3)
            rec = recover(s, task, c2, 5000, task.task_id)
            self.assertTrue(rec.finished)
            self.assertEqual(rec.result, task.secret)
            self.assertNotEqual(rec.resumed_from, "")
            c2.close()

    def test_fast_path_can_finish_alone(self):
        with tempfile.TemporaryDirectory() as d:
            c = AttemptCache(d, write_method=3)
            s = GreedyLockSolver()
            task = LockTask("quick-bit-demo-3", length=6)
            out = fast_attempt(s, task, c, 200, task.task_id)
            self.assertTrue(out.finished)
            self.assertEqual(out.path, "fast")
            c.close()

    def test_custom_solver_is_pluggable(self):
        # A different task/solver: count up to a target, fast path capped.
        class Counter:
            name = "counter"
            def initial_state(self, task): return 0
            def expand(self, task, st): return [("+1", st + 1)] if st < task else []
            def check(self, task, st): return "solved" if st == task else "partial"
            def progress(self, task, st): return st / task
            def key(self, st): return str(st)
        with tempfile.TemporaryDirectory() as d:
            c = AttemptCache(d, write_method=3)
            out = run_task(Counter(), 50, c, "count50", 10, 1000)
            self.assertTrue(out.finished)
            self.assertEqual(out.result, 50)
            self.assertEqual(out.resumed_from, 10)
            c.close()


if __name__ == "__main__":
    unittest.main()
