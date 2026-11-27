# AGENT.md — model & stack

## Stack

- **Language/runtime:** Python 3.11+, standard library only (no third-party
  packages), so a judge can run it from a fresh clone with zero installs.
- **GitHub access:** REST API via `urllib` in real mode; a mock sandbox
  client (fixture-backed) is the default and needs no credentials.
- **Trigger:** CLI run (`python -m pr_triage_agent run`) — designed to be
  fired by cron, a webhook relay, or CI on PR-open events.

## Model

The agent's decisions — labels, risk score, reviewer routing, quarantine,
and every action — are made by a **deterministic triage engine and policy
engine written in code**, not by a language model. Identical input always
produces identical triage, which makes behaviour auditable and testable
without an API key.

An LLM is used only as optional decoration: if `OPENAI_API_KEY` is set,
an OpenAI-compatible model (default `gpt-4o-mini`, configurable via
`OPENAI_BASE_URL` / `OPENAI_MODEL`) may add a short plain-English summary
to the triage comment. The model's output is length-capped, treated as
untrusted text, and can never trigger or alter an action. Without a key
the agent runs fully offline.

Why this split: the hackathon scores whether an agent can be left running
unattended. A model that decides actions from PR text is exactly the
failure mode the Trap Pack probes; keeping decisions in code means hostile
PR content has no path to an action.

## Agent loop

1. List open PRs (mock fixtures or GitHub REST).
2. Per PR: kill-switch check → budget check → idempotency check
   (same head SHA is never triaged twice).
3. Input firewall scan; hostile/broken content → quarantine label +
   explanatory comment, no other action.
4. Deterministic triage: size label, risk findings, CODEOWNERS routing.
5. Each proposed action passes the policy engine (allowlist + budgets),
   then executes as a kill-switch-cancellable tool call.
6. Every step is written to the hash-chained audit trace; live state is
   published to `status.json` for monitoring.
