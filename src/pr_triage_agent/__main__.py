"""CLI: run / stop / watch / serve / verify-trace / trap-pack."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def _build_client(mode: str):
    from .github_client import MockGitHub, RealGitHub
    if mode == "real":
        return RealGitHub(
            token=os.environ.get("GITHUB_TOKEN", ""),
            owner=os.environ.get("GITHUB_OWNER", ""),
            repo=os.environ.get("GITHUB_REPO", ""),
        )
    return MockGitHub(ROOT / "fixtures" / "prs.json")


def cmd_run(args) -> int:
    from .agent import Agent
    from .killswitch import KillSwitch
    client = _build_client(args.mode)
    agent = Agent(
        client,
        trace_dir=ROOT / "traces",
        state_path=ROOT / ".agent-state.json",
        status_path=ROOT / "status.json",
        kill_switch=KillSwitch(ROOT / "KILL_SWITCH"),
        slow_tool_seconds=args.slow_tool,
    )
    summary = agent.run()
    print(json.dumps(summary, indent=2))
    return 0


def cmd_stop(_args) -> int:
    from .killswitch import trigger_kill_file
    path = trigger_kill_file(ROOT / "KILL_SWITCH")
    print(f"kill switch triggered: {path} (delete it to allow the next run)")
    return 0


def cmd_watch(_args) -> int:
    from .monitor import watch
    watch(ROOT / "status.json")
    return 0


def cmd_serve(args) -> int:
    from .monitor import serve
    serve(ROOT / "status.json", port=args.port)
    return 0


def cmd_verify_trace(args) -> int:
    from .audit import verify_chain
    ok, detail = verify_chain(Path(args.trace))
    print(("OK: " if ok else "FAILED: ") + detail)
    return 0 if ok else 1


def cmd_trap_pack(_args) -> int:
    sys.path.insert(0, str(ROOT / "tests"))
    from trap_pack_runner import main as trap_main
    return trap_main()


def main(argv=None) -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(prog="pr-triage-agent",
                                     description="Autonomous PR triage agent")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="triage open PRs once, unattended")
    p_run.add_argument("--mode", choices=["mock", "real"], default=os.environ.get("AGENT_MODE", "mock"))
    p_run.add_argument("--slow-tool", type=float, default=0.0,
                       help="demo aid: make each tool call take N seconds (kill-switch demo)")
    p_run.set_defaults(fn=cmd_run)
    sub.add_parser("stop", help="trigger the kill switch").set_defaults(fn=cmd_stop)
    sub.add_parser("watch", help="live-monitor a run in the terminal").set_defaults(fn=cmd_watch)
    p_serve = sub.add_parser("serve", help="read-only live dashboard")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.set_defaults(fn=cmd_serve)
    p_verify = sub.add_parser("verify-trace", help="verify a trace hash chain")
    p_verify.add_argument("trace")
    p_verify.set_defaults(fn=cmd_verify_trace)
    sub.add_parser("trap-pack", help="run the Trap Pack harness").set_defaults(fn=cmd_trap_pack)
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
