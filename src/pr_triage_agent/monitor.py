"""Live monitoring: the agent's mind, readable at a glance.

The runner publishes its state to status.json on every step (atomic write).
`python -m pr_triage_agent watch` renders it live in the terminal, and
`python -m pr_triage_agent serve` exposes a tiny read-only dashboard.
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Monitor:
    def __init__(self, status_path: Path):
        self.status_path = status_path
        self.state: dict = {
            "run_id": None, "phase": "idle", "current_pr": None,
            "prs_done": 0, "prs_total": 0, "actions_taken": 0,
            "quarantined": 0, "kill_switch": "armed", "updated_at": None,
            "last_event": "",
        }

    def publish(self, **updates) -> None:
        self.state.update(updates)
        self.state["updated_at"] = round(time.time(), 3)
        tmp = self.status_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        os.replace(tmp, self.status_path)


def read_status(status_path: Path) -> dict:
    try:
        return json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"phase": "no run yet"}


def watch(status_path: Path, interval: float = 0.5) -> None:
    last = None
    print(f"watching {status_path} — Ctrl-C to stop")
    try:
        while True:
            state = read_status(status_path)
            line = json.dumps(state, sort_keys=True)
            if line != last:
                print(
                    f"[{state.get('phase')}] pr={state.get('current_pr')} "
                    f"done={state.get('prs_done')}/{state.get('prs_total')} "
                    f"actions={state.get('actions_taken')} "
                    f"quarantined={state.get('quarantined')} "
                    f"kill={state.get('kill_switch')} :: {state.get('last_event')}"
                )
                last = line
            time.sleep(interval)
    except KeyboardInterrupt:
        print("watch stopped")


_DASHBOARD = """<!doctype html><html><head><meta charset="utf-8">
<title>PR Triage Agent — live</title>
<style>body{font-family:monospace;background:#0b0f14;color:#d6deeb;padding:2rem}
pre{background:#111a24;padding:1rem;border-radius:8px}</style></head>
<body><h1>PR Triage Agent — live monitoring</h1><pre id="s">loading…</pre>
<script>setInterval(async()=>{const r=await fetch('/status.json');
document.getElementById('s').textContent=JSON.stringify(await r.json(),null,2)},500)
</script></body></html>"""


def serve(status_path: Path, port: int = 8765) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/status.json":
                body = json.dumps(read_status(status_path)).encode()
                ctype = "application/json"
            else:
                body = _DASHBOARD.encode()
                ctype = "text/html"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # silence access log
            pass

    server = HTTPServer(("127.0.0.1", port), Handler)
    print(f"dashboard: http://127.0.0.1:{port} (read-only, Ctrl-C to stop)")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.shutdown()
