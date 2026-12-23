"""Persistent attempt cache for AI work.

Records are kept in memory for fast lookup (dict by task + key) and appended to a
checksummed journal on disk so the cache survives restarts. Compaction rewrites the
whole cache as a snapshot through the winning bit-write method.
"""
from __future__ import annotations

import json
import os
import time
import zlib
from pathlib import Path

from . import bitwrite


def _line(obj: dict) -> bytes:
    body = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    crc = zlib.crc32(body.encode())
    return (json.dumps({"crc": crc, "rec": obj}, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _parse(line: bytes) -> dict | None:
    try:
        obj = json.loads(line)
        body = json.dumps(obj["rec"], sort_keys=True, separators=(",", ":"))
        if zlib.crc32(body.encode()) != obj["crc"]:
            return None
        return obj["rec"]
    except Exception:
        return None


class AttemptCache:
    def __init__(self, directory: os.PathLike | str, write_method: int | None = None):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.journal = self.dir / "cache.journal"
        self.snapshot = self.dir / "cache.snapshot"
        self.write_method = write_method
        self.records: list[dict] = []
        self.by_task: dict[str, list[int]] = {}
        self.by_key: dict[tuple[str, str], int] = {}
        self.success: dict[str, int] = {}
        self.corrupt_lines = 0
        self.truncated_tail = False
        self.loaded_from_disk = 0
        self._load()
        if self.truncated_tail:
            # cut off the torn tail so later appends are not glued to it
            raw = self.journal.read_bytes()
            keep = raw[: raw.rfind(b"\n") + 1]
            self.journal.write_bytes(keep)
        self._fh = open(self.journal, "ab")

    # ---------- persistence ----------
    def _ingest(self, rec: dict) -> None:
        idx = len(self.records)
        self.records.append(rec)
        self.by_task.setdefault(rec["task"], []).append(idx)
        self.by_key[(rec["task"], rec["key"])] = idx  # latest wins
        if rec.get("status") == "success":
            self.success[rec["task"]] = idx

    def _read_lines(self, path: Path) -> tuple[list[dict], bool]:
        if not path.exists():
            return [], False
        raw = path.read_bytes()
        truncated = bool(raw) and not raw.endswith(b"\n")
        lines = raw.split(b"\n")
        if truncated:
            lines = lines[:-1]  # drop a torn final line from a crash mid-append
        out = []
        for ln in lines:
            if not ln:
                continue
            rec = _parse(ln)
            if rec is None:
                self.corrupt_lines += 1
                continue
            out.append(rec)
        return out, truncated

    def _load(self) -> None:
        snap, _ = self._read_lines(self.snapshot)
        journ, self.truncated_tail = self._read_lines(self.journal)
        for rec in snap + journ:
            self._ingest(rec)
        self.loaded_from_disk = len(snap) + len(journ)

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self._fh.close()

    def compact(self) -> dict:
        """Rewrite all records into a snapshot using the winning bit-write method."""
        self.close()
        data = b"".join(_line(r) for r in self.records)
        method = self.write_method if self.write_method is not None else bitwrite.winner()[0]
        t0 = time.perf_counter()
        bitwrite.write_file_atomic(self.snapshot, data, method)
        dt = time.perf_counter() - t0
        # snapshot now holds everything; start a fresh journal
        with open(self.journal, "wb") as f:
            f.flush()
            os.fsync(f.fileno())
        self._fh = open(self.journal, "ab")
        return {"method": bitwrite.METHODS[method], "bytes": len(data), "bits": len(data) * 8,
                "seconds": dt, "records": len(self.records)}

    # ---------- api ----------
    def put(self, task: str, key: str, state, status: str, progress: float = 0.0,
            source: str = "fast", note: str = "", result=None) -> dict:
        rec = {"seq": len(self.records), "task": task, "key": key, "state": state,
               "status": status, "progress": progress, "source": source, "note": note,
               "result": result, "t": time.time()}
        self._ingest(rec)
        self._fh.write(_line(rec))
        self._fh.flush()
        return rec

    def lookup(self, task: str, key: str) -> dict | None:
        """Fast path: O(1) lookup of the latest record for (task, key)."""
        i = self.by_key.get((task, key))
        return None if i is None else self.records[i]

    def finished_result(self, task: str) -> dict | None:
        i = self.success.get(task)
        return None if i is None else self.records[i]

    def all_for(self, task: str) -> list[dict]:
        return [self.records[i] for i in self.by_task.get(task, [])]

    def __len__(self) -> int:
        return len(self.records)
