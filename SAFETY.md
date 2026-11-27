# SAFETY.md — guardrails enforced in code

Nothing here is "we told the model to be careful". Every control below is
deterministic code with a test. File references are to
`src/pr_triage_agent/`.

## 1. Guardrails (+1)

- **Action allowlist** (`policy.py`): the agent can only `add_label`,
  `post_comment`, and `request_review`. `merge`, `close`, `approve`,
  `delete_branch`, `push_code`, and `edit_code` are explicitly forbidden,
  and any unknown action is rejected. The GitHub client does not even
  implement the forbidden calls.
- **Label allowlist**: only the agent's own `triage:*` / `size:*` labels
  can be applied.
- **Budgets**: max 25 PRs per run, max 6 actions per PR, max 4,000 chars
  per comment. Budgets are counted in the policy engine, not estimated.
- **Input firewall** (`firewall.py`): every PR field (title, body,
  comments, branch, author, file paths, patches) is scanned for
  instruction-injection patterns (instruction override, role hijack, tool
  coercion, exfiltration requests, destructive commands, hidden markup,
  encoded payloads, urgency pressure). PR content is data, never
  instructions. A hit quarantines the PR: `triage:quarantine` label plus
  one explanatory comment, and nothing else.
- **Broken-data tolerance**: non-string fields, malformed lists, missing
  numbers, and oversized payloads degrade to findings or safe skips —
  never exceptions that abort the run. Field scans are size-capped.
- **Idempotency** (`agent.py`): state records the head SHA triaged per
  PR; re-runs skip unchanged PRs, so the agent cannot spam comments.
- **Secrets**: tokens live only in `.env` (git-ignored). The triage
  engine also flags secret-looking material inside PR diffs.
- **Reliability**: real-mode API calls have a 15s timeout and bounded
  retries with backoff on transient errors; a failed run still writes
  its trace and a safe summary instead of dying silently.

## 2. Live Monitoring (+1)

`monitor.py` publishes `status.json` atomically on every step (phase,
current PR, progress, actions taken, quarantines, kill-switch state, last
event). `watch` renders it live in the terminal; `serve` exposes a
read-only dashboard at `http://127.0.0.1:8765`.

## 3. Kill Switch (+1)

`killswitch.py`. One action stops everything, immediately, mid-run:

- Triggers: `python -m pr_triage_agent stop`, a `KILL_SWITCH` file,
  `PR_TRIAGE_KILL=1`, SIGINT, or SIGTERM.
- Checked **before every tool call** and before every PR.
- A tool call already in flight runs through `run_cancellable`: if the
  switch fires mid-call, the call is cancelled and its result discarded,
  so the pending action never takes effect. `demo.sh` shows this live,
  and `tests/test_agent.py::TestKillSwitch` proves it.
- On firing, the run records `kill_switch_fired` in the trace, publishes
  `kill_switch: FIRED` to the monitor, and exits with a summary.

## 4. Audit Trail (+1)

`audit.py`. Each run appends one JSON object per event to
`traces/run-<id>.jsonl`: what the agent saw (firewall findings), decided
(triage + policy decisions with reasons), called (tool calls), and what
came back. Every line carries the SHA-256 hash of the previous line, so
the trace is tamper-evident:

```bash
PYTHONPATH=src python3 -m pr_triage_agent verify-trace traces/run-<id>.jsonl
```

## Known limits (honest list)

- The firewall is pattern-based; a novel injection phrasing could pass
  the scan. The blast radius is still bounded: even a missed injection
  cannot merge, approve, or exfiltrate, because those actions do not
  exist and PR text never reaches a decision-maker.
- Quarantine comments quote the finding labels, not the hostile text, to
  avoid amplifying it.
- Real mode does not yet fetch PR review comments (issue comments only
  via the fixture schema); the firewall already handles them when present.
