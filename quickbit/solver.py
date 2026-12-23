"""Pluggable solver interface and a deterministic local demo solver.

A solver only has to provide:
  initial_state(task)             -> state
  expand(task, state)             -> iterable of (action, next_state)   (the moves it can try)
  check(task, state)              -> "solved" | "partial" | "dead"
  progress(task, state)           -> float, bigger = closer to done
  key(state)                      -> str, cache key for the state

No network, no API key and no paid model is needed for the demo solver.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol


class Solver(Protocol):
    name: str
    def initial_state(self, task: Any) -> Any: ...
    def expand(self, task: Any, state: Any) -> Iterable[tuple[Any, Any]]: ...
    def check(self, task: Any, state: Any) -> str: ...
    def progress(self, task: Any, state: Any) -> float: ...
    def key(self, state: Any) -> str: ...


@dataclass
class LockTask:
    """Demo task: open a combination lock of a given length.

    The lock only tells you whether the symbols entered so far are a correct prefix
    ("partial"), wrong ("dead"), or the whole combination ("solved"). The secret is
    derived deterministically from the task name, so runs are repeatable. Feedback is
    the length of the matching prefix, like a real lock that clicks on each correct turn.
    """
    task_id: str
    length: int = 12
    alphabet: str = "0123456789"
    secret: str = field(default="")

    def __post_init__(self):
        if not self.secret:
            h = hashlib.sha256(self.task_id.encode()).digest()
            self.secret = "".join(self.alphabet[b % len(self.alphabet)] for b in h[: self.length])


class GreedyLockSolver:
    """Deterministic demo 'AI': it tries symbols in a fixed preference order."""
    name = "greedy-lock-demo"

    def __init__(self, preference: str | None = None):
        self.preference = preference

    def initial_state(self, task: LockTask) -> str:
        return ""

    def order(self, task: LockTask) -> str:
        return self.preference or task.alphabet

    def expand(self, task: LockTask, state: str):
        if len(state) >= task.length:
            return []
        return [(c, state + c) for c in self.order(task)]

    def check(self, task: LockTask, state: str) -> str:
        if not task.secret.startswith(state):
            return "dead"
        return "solved" if len(state) == task.length else "partial"

    def progress(self, task: LockTask, state: str) -> float:
        n = 0
        for a, b in zip(state, task.secret):
            if a != b:
                break
            n += 1
        return n / task.length

    def key(self, state: str) -> str:
        return state if state else "<start>"
