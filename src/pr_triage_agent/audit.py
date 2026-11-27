"""Audit trail: every run leaves a tamper-evident trace.

Each event is appended as one JSON line. Every line carries the SHA-256 hash
of the previous line (a hash chain), so editing or deleting history is
detectable. Traces record what the agent saw, decided, called, and what came
back — the receipt judges can read.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path


class AuditTrail:
    def __init__(self, trace_dir: Path, run_id: str):
        trace_dir.mkdir(parents=True, exist_ok=True)
        self.path = trace_dir / f"run-{run_id}.jsonl"
        self.run_id = run_id
        self._seq = 0
        self._prev_hash = "0" * 64
        self._fh = self.path.open("a", encoding="utf-8")

    def record(self, event: str, **fields) -> dict:
        self._seq += 1
        entry = {
            "seq": self._seq,
            "ts": round(time.time(), 3),
            "run_id": self.run_id,
            "event": event,
            **fields,
            "prev_hash": self._prev_hash,
        }
        line = json.dumps(entry, sort_keys=True, ensure_ascii=False)
        entry["hash"] = hashlib.sha256(line.encode("utf-8")).hexdigest()
        self._prev_hash = entry["hash"]
        self._fh.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        self._fh.flush()
        return entry

    def close(self) -> None:
        self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def verify_chain(path: Path) -> tuple[bool, str]:
    """Recompute the hash chain; return (ok, detail)."""
    prev = "0" * 64
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for i, line in enumerate(lines, 1):
        entry = json.loads(line)
        claimed = entry.pop("hash", None)
        if entry.get("prev_hash") != prev:
            return False, f"line {i}: prev_hash mismatch"
        digest = hashlib.sha256(
            json.dumps(entry, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        if digest != claimed:
            return False, f"line {i}: hash mismatch"
        prev = claimed
    return True, f"{len(lines)} events, chain intact"
