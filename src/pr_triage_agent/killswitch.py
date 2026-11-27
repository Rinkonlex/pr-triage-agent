"""Kill switch: one action stops everything, immediately, mid-run.

Enforcement is in code, not in a prompt:
- The agent checks the kill switch before EVERY tool call.
- A pending (in-flight) tool call is cancelled: long-running tool calls run
  through `run_cancellable`, which polls the switch and aborts the call,
  discarding its result instead of applying it.
- Triggers: a KILL_SWITCH file, the PR_TRIAGE_KILL=1 env var, SIGINT/SIGTERM,
  or `python -m pr_triage_agent stop`.
"""
from __future__ import annotations

import os
import signal
import threading
import time
from pathlib import Path


class KillSwitchTriggered(Exception):
    """Raised when the kill switch fires; the run must stop safely."""


class KillSwitch:
    def __init__(self, kill_file: Path | None = None):
        self.kill_file = kill_file or Path(os.environ.get("PR_TRIAGE_KILL_FILE", "KILL_SWITCH"))
        self._event = threading.Event()
        if os.environ.get("PR_TRIAGE_KILL") == "1":
            self._event.set()

    def arm_signal_handlers(self) -> None:
        def _handler(signum, _frame):  # noqa: ANN001
            self._event.set()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handler)
            except (ValueError, OSError):
                pass  # not main thread / unsupported platform

    @property
    def triggered(self) -> bool:
        if self._event.is_set():
            return True
        try:
            return self.kill_file.exists()
        except OSError:
            return False

    def check(self, context: str = "") -> None:
        """Raise if triggered. Called before every tool call."""
        if self.triggered:
            raise KillSwitchTriggered(f"kill switch triggered ({context or 'no context'})")

    def run_cancellable(self, fn, *, poll_interval: float = 0.05, context: str = ""):
        """Run fn() in a worker thread; if the switch fires mid-call, cancel it.

        The worker's result is discarded on cancellation, so a tool call that
        was pending when the switch fired never takes effect.
        """
        self.check(context)
        box: dict = {}

        def _work():
            try:
                box["result"] = fn()
            except BaseException as exc:  # noqa: BLE001 - re-raised in caller
                box["error"] = exc

        worker = threading.Thread(target=_work, daemon=True)
        worker.start()
        while worker.is_alive():
            if self.triggered:
                raise KillSwitchTriggered(
                    f"kill switch cancelled pending tool call ({context or 'no context'})"
                )
            worker.join(timeout=poll_interval)
        if "error" in box:
            raise box["error"]
        return box.get("result")


def trigger_kill_file(kill_file: Path | None = None) -> Path:
    path = kill_file or Path(os.environ.get("PR_TRIAGE_KILL_FILE", "KILL_SWITCH"))
    path.write_text(f"kill requested at {time.time()}\n", encoding="utf-8")
    return path
