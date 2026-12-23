"""Fast path + system bot recovery over the attempt cache."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .cache import AttemptCache


@dataclass
class Outcome:
    task: str
    finished: bool
    result: Any = None
    path: str = ""                 # "cache-hit" | "fast" | "recovery"
    fast_steps: int = 0
    recovery_steps: int = 0
    cache_records_scanned: int = 0
    resumed_from: Any = None
    best_progress: float = 0.0
    reason: str = ""
    log: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def fast_attempt(solver, task: Any, cache: AttemptCache, budget: int, task_id: str) -> Outcome:
    """Normal path: answer from cache if the task was already finished, otherwise let the
    solver try greedily with a small step budget, recording every attempt."""
    out = Outcome(task=task_id, finished=False, path="fast")
    done = cache.finished_result(task_id)
    if done is not None:
        out.finished, out.result, out.path = True, done["result"], "cache-hit"
        out.best_progress = 1.0
        out.log.append("fast lookup: finished result already in cache")
        return out

    state = solver.initial_state(task)
    steps = 0
    while steps < budget:
        if solver.check(task, state) == "solved":
            break
        moved = False
        for action, nxt in solver.expand(task, state):
            if steps >= budget:
                break
            cached = cache.lookup(task_id, solver.key(nxt))
            steps += 1
            verdict = cached["status"] if cached is not None else solver.check(task, nxt)
            if cached is None:
                cache.put(task_id, solver.key(nxt), nxt, verdict, solver.progress(task, nxt),
                          source="fast", note=f"fast tried {action!r}")
            if verdict in ("partial", "success", "solved"):
                state, moved = nxt, True
                break
        if not moved:
            out.log.append(f"fast path stuck at {state!r} after {steps} steps")
            break
    out.fast_steps = steps
    out.best_progress = solver.progress(task, state)
    if solver.check(task, state) == "solved":
        cache.put(task_id, solver.key(state), state, "success", 1.0, source="fast", result=state)
        out.finished, out.result = True, state
        out.log.append("fast path finished the task")
    else:
        cache.put(task_id, solver.key(state), state, "incomplete", out.best_progress, source="fast",
                  note="fast path could not finish within its budget")
        out.reason = "fast path did not finish"
        out.log.append(f"fast path stopped at {state!r} (progress {out.best_progress:.2f})")
    return out


def recover(solver, task: Any, cache: AttemptCache, budget: int, task_id: str,
            out: Outcome | None = None) -> Outcome:
    """System bot: go through the whole cache for this task, reuse the best partial
    progress, and keep searching (depth-first with backtracking) more slowly until the
    task is finished or the recovery budget runs out."""
    out = out or Outcome(task=task_id, finished=False)
    out.path = "recovery"
    done = cache.finished_result(task_id)
    if done is not None:
        out.finished, out.result, out.best_progress = True, done["result"], 1.0
        out.log.append("recovery: finished result already in cache")
        return out

    # 1. go through the whole cache
    records = cache.all_for(task_id)
    out.cache_records_scanned = len(records)
    dead: set[str] = set()
    viable: list[tuple[float, int, Any]] = []
    for r in records:
        k = solver.key(r["state"])
        if r["status"] == "dead":
            dead.add(k)
        elif r["status"] in ("partial", "incomplete"):
            viable.append((solver.progress(task, r["state"]), len(str(r["state"])), r["state"]))
    start = solver.initial_state(task)
    if viable:
        viable.sort(key=lambda t: (t[0], t[1]))
        cand = viable[-1][2]
        if solver.check(task, cand) != "dead":
            start = cand
    out.resumed_from = start
    out.log.append(f"recovery scanned {len(records)} cached records, {len(dead)} known dead ends; "
                   f"resuming from {start!r}")

    # 2. continue slowly: DFS with backtracking, skipping cached dead ends, recording new attempts
    steps = 0
    stack: list[tuple[Any, Any]] = [(start, iter(list(solver.expand(task, start))))]
    best = solver.progress(task, start)
    exhausted = False
    while stack:
        state, it = stack[-1]
        if solver.check(task, state) == "solved":
            cache.put(task_id, solver.key(state), state, "success", 1.0, source="recovery", result=state)
            out.finished, out.result, out.best_progress = True, state, 1.0
            out.recovery_steps = steps
            out.log.append(f"recovery finished after {steps} slow steps")
            return out
        if steps >= budget:
            break
        advanced = False
        for action, nxt in it:
            if steps >= budget:
                break
            k = solver.key(nxt)
            steps += 1
            if k in dead:
                continue  # reuse cached knowledge: already known to fail
            cached = cache.lookup(task_id, k)
            verdict = cached["status"] if cached is not None else solver.check(task, nxt)
            if cached is None or cached["source"] != "recovery":
                cache.put(task_id, k, nxt, verdict, solver.progress(task, nxt), source="recovery",
                          note=f"recovery tried {action!r}")
            if verdict == "dead":
                dead.add(k)
                continue
            best = max(best, solver.progress(task, nxt))
            stack.append((nxt, iter(list(solver.expand(task, nxt)))))
            advanced = True
            break
        if not advanced and steps < budget:
            stack.pop()  # backtrack
    else:
        exhausted = True
    out.recovery_steps = steps
    out.best_progress = best
    out.finished = False
    out.reason = ("recovery budget exhausted before finishing" if not exhausted
                  else "search space exhausted without a solution")
    cache.put(task_id, "<recovery-unfinished>", start, "unfinished", best, source="recovery",
              note=out.reason)
    out.log.append(f"recovery did NOT finish: {out.reason} ({steps} slow steps)")
    return out


def run_task(solver, task: Any, cache: AttemptCache, task_id: str, fast_budget: int,
             recovery_budget: int) -> Outcome:
    out = fast_attempt(solver, task, cache, fast_budget, task_id)
    if out.finished:
        return out
    return recover(solver, task, cache, recovery_budget, task_id, out)
