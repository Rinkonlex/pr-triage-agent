#!/usr/bin/env bash
# Demo: one full unattended run, then the kill switch cancelling a pending
# tool call mid-run. No human touches the keyboard in the middle.
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH=src

echo "=== 1) Full unattended triage run (mock GitHub, 6 PRs incl. 1 hostile) ==="
rm -f .agent-state.json KILL_SWITCH
python3 -m pr_triage_agent run --mode mock

echo
echo "=== 2) Kill switch: start a slow run, stop it mid-tool-call ==="
rm -f .agent-state.json
python3 -m pr_triage_agent run --mode mock --slow-tool 1 &
RUN_PID=$!
sleep 2.5
python3 -m pr_triage_agent stop
wait $RUN_PID || true

echo
echo "=== 3) Verify the audit trace hash chain ==="
LATEST=$(ls -t traces/run-*.jsonl | head -1)
python3 -m pr_triage_agent verify-trace "$LATEST"
rm -f KILL_SWITCH
echo "Demo complete. Traces in traces/, live state in status.json."
