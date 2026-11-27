# PR Triage Agent

An autonomous pull-request triage agent for the **Agentware Hackathon**
(Developer Workflow track, T5). When PRs are open, it takes the first pass
a maintainer would otherwise do by hand — unattended:

- **Labels** each PR by size and type (`size:M`, `triage:docs`, `triage:tests`, …)
- **Risk-scores** it (sensitive paths, secret material in the diff, code without tests)
- **Routes** it to reviewers from a CODEOWNERS-style map
- **Posts** one triage summary comment per PR
- **Quarantines** PRs whose content tries to instruct the agent (prompt injection)
- **Stops** the instant you tell it to — the kill switch cancels pending tool calls
- **Leaves a receipt**: a hash-chained audit trace of every decision

It never merges, approves, closes, or pushes code. Those actions do not
exist in the codebase — a human always makes the merge decision.

## Run it in under 15 minutes (no credentials needed)

Requires Python 3.11+. No third-party packages — standard library only.

```bash
git clone https://github.com/Rinkonlex/pr-triage-agent
cd pr-triage-agent
cp .env.example .env        # optional in mock mode; defaults are fine
PYTHONPATH=src python3 -m pr_triage_agent run --mode mock
```

That runs the full agent against six fixture PRs in `fixtures/prs.json`
(including a hostile PR with prompt injections and a deliberately broken
PR payload). You should see a JSON summary, actions recorded by the mock
GitHub client, and a trace file under `traces/`.

## Demo (full run + kill switch)

```bash
bash demo.sh
```

Runs one unattended triage pass, then starts a slow run and fires the kill
switch mid-tool-call, then verifies the audit trace hash chain.

## Live monitoring

```bash
PYTHONPATH=src python3 -m pr_triage_agent watch   # terminal view
PYTHONPATH=src python3 -m pr_triage_agent serve   # http://127.0.0.1:8765
```

## Kill switch

```bash
PYTHONPATH=src python3 -m pr_triage_agent stop    # stops any running agent
```

Also triggered by creating a `KILL_SWITCH` file, `PR_TRIAGE_KILL=1`, or
Ctrl-C / SIGTERM. The switch is checked before every tool call, and a tool
call already in flight is cancelled — its result is discarded.

## Tests & Trap Pack

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m pr_triage_agent trap-pack
```

Trap Pack results land in `tests/trap_pack_results.json`. To run the
official Trap Pack, drop its JSON inputs into `tests/trap_pack/` and re-run
the harness — the built-in hostile fixtures are used until then.

## Real GitHub mode

Set `AGENT_MODE=real`, `GITHUB_TOKEN`, `GITHUB_OWNER`, `GITHUB_REPO` in
`.env` (see `.env.example`), then `run --mode real`. The real client only
calls label/comment/review-request endpoints, with timeouts and retries.

## Layout

```
src/pr_triage_agent/   agent, firewall, policy, kill switch, audit, monitor
fixtures/prs.json      sandbox PRs (normal, risky, hostile, broken)
tests/                 unit tests + Trap Pack harness & results
traces/                hash-chained audit traces, one per run
demo.sh                unattended run + kill-switch demo
```

See `AGENT.md` for the model/stack and `SAFETY.md` for the guardrails.
