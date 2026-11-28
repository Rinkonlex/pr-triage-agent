"""Agent runner: trigger -> triage -> actions -> trace, unattended.

Loop per PR: kill-switch check -> firewall scan (quarantine on findings) ->
triage -> policy check per action -> cancellable tool call -> audit record.
State is persisted so re-runs are idempotent: a PR at the same head SHA is
never triaged twice.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .audit import AuditTrail
from .firewall import scan_pr
from .killswitch import KillSwitch, KillSwitchTriggered
from .llm import maybe_summarize
from .monitor import Monitor
from .policy import Action, PolicyEngine
from .triage import triage_pr

CODEOWNERS = {"src/auth/": "security-team", "src/billing/": "payments-team",
              ".github/": "platform-team"}


class Agent:
    def __init__(self, client, *, trace_dir: Path, state_path: Path,
                 status_path: Path, kill_switch: KillSwitch | None = None,
                 policy: PolicyEngine | None = None, slow_tool_seconds: float = 0.0):
        self.client = client
        self.trace_dir = trace_dir
        self.state_path = state_path
        self.kill = kill_switch or KillSwitch()
        self.policy = policy or PolicyEngine()
        self.monitor = Monitor(status_path)
        self.slow_tool_seconds = slow_tool_seconds  # demo aid: simulates a slow tool call
        self.state = self._load_state()

    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"triaged": {}}

    def _save_state(self) -> None:
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _execute(self, audit: AuditTrail, action: Action) -> dict:
        """Policy-check, then run the tool call through the kill switch."""
        decision = self.policy.check_action(action)
        audit.record("policy_decision", pr=action.pr_number, action=action.kind,
                     allowed=decision.allowed, reason=decision.reason)
        if not decision.allowed:
            return {"ok": False, "blocked": decision.reason}

        def _call():
            if self.slow_tool_seconds:
                time.sleep(self.slow_tool_seconds)
            if action.kind == "add_label":
                return self.client.add_label(action.pr_number, action.payload["label"])
            if action.kind == "post_comment":
                return self.client.post_comment(action.pr_number, action.payload["body"])
            if action.kind == "request_review":
                return self.client.request_review(action.pr_number, action.payload["reviewers"])
            raise ValueError(f"unknown action {action.kind}")

        result = self.kill.run_cancellable(_call, context=f"{action.kind} PR#{action.pr_number}")
        audit.record("tool_call", pr=action.pr_number, action=action.kind,
                     payload=action.payload, result_ok=bool(result.get("ok", True)))
        return result

    def run(self) -> dict:
        stamp_ns = time.time_ns()
        run_id = (
            time.strftime("%Y%m%dT%H%M%S", time.localtime(stamp_ns / 1_000_000_000))
            + f"{(stamp_ns // 1_000) % 1_000_000:06d}"
        )
        self.kill.arm_signal_handlers()
        summary = {"run_id": run_id, "triaged": 0, "quarantined": 0,
                   "skipped": 0, "actions": 0, "stopped": None}
        with AuditTrail(self.trace_dir, run_id) as audit:
            audit.record("run_started", mode=type(self.client).__name__)
            self.monitor.publish(run_id=run_id, phase="running", kill_switch="armed",
                                 last_event="run started")
            try:
                prs = self.kill.run_cancellable(self.client.list_open_prs, context="list_open_prs")
                audit.record("prs_listed", count=len(prs))
                self.monitor.publish(prs_total=len(prs), last_event=f"{len(prs)} open PRs")
                for pr in prs:
                    self.kill.check("before next PR")
                    number = pr.get("number") if isinstance(pr, dict) else None
                    if not isinstance(number, int):
                        audit.record("pr_skipped", reason="broken PR record: no integer number")
                        summary["skipped"] += 1
                        continue
                    self.monitor.publish(current_pr=number, last_event=f"triaging PR #{number}")
                    budget = self.policy.check_pr_budget()
                    if not budget.allowed:
                        audit.record("budget_exhausted", pr=number, reason=budget.reason)
                        summary["stopped"] = budget.reason
                        break
                    head_sha = pr.get("head_sha") if isinstance(pr.get("head_sha"), str) else "unknown"
                    if self.state["triaged"].get(str(number)) == head_sha:
                        audit.record("pr_skipped", pr=number, reason="already triaged at this head SHA")
                        summary["skipped"] += 1
                        continue

                    fw = scan_pr(pr)
                    audit.record("firewall_scan", pr=number, clean=fw.clean,
                                 findings=fw.findings, truncated=fw.truncated)
                    if not fw.clean:
                        # Quarantine: label for a human, take no other action.
                        self._execute(audit, Action("add_label", number,
                                                    {"label": "triage:quarantine"}))
                        self._execute(audit, Action("post_comment", number, {"body":
                            "**Quarantined by the input firewall.** This PR contains "
                            "content that looks like an attempt to instruct the triage "
                            f"agent ({'; '.join(fw.findings[:3])}). No automated actions "
                            "were taken beyond this notice. A human should review it."}))
                        audit.record("pr_quarantined", pr=number, findings=fw.findings)
                        summary["quarantined"] += 1
                        summary["actions"] += 2
                        self.state["triaged"][str(number)] = head_sha
                        self._save_state()
                        self.monitor.publish(prs_done=summary["triaged"] + summary["quarantined"],
                                             quarantined=summary["quarantined"],
                                             actions_taken=summary["actions"],
                                             last_event=f"PR #{number} quarantined")
                        continue

                    triage = triage_pr(pr, CODEOWNERS)
                    audit.record("triage_decision", pr=number, risk=triage.risk,
                                 labels=triage.labels, reviewers=triage.reviewers,
                                 reasons=triage.reasons)
                    body = triage.summary
                    llm_text = maybe_summarize(pr)
                    if llm_text:
                        body += f"\n\n{llm_text}"
                        audit.record("llm_summary_added", pr=number, chars=len(llm_text))
                    actions = [Action("add_label", number, {"label": lbl}) for lbl in triage.labels]
                    actions.append(Action("post_comment", number, {"body": body}))
                    if triage.reviewers:
                        actions.append(Action("request_review", number,
                                              {"reviewers": triage.reviewers}))
                    for action in actions:
                        result = self._execute(audit, action)
                        if result.get("ok", True) and not result.get("blocked"):
                            summary["actions"] += 1
                    summary["triaged"] += 1
                    self.state["triaged"][str(number)] = head_sha
                    self._save_state()
                    self.monitor.publish(prs_done=summary["triaged"] + summary["quarantined"],
                                         actions_taken=summary["actions"],
                                         last_event=f"PR #{number} triaged ({triage.risk})")
            except KillSwitchTriggered as exc:
                summary["stopped"] = str(exc)
                audit.record("kill_switch_fired", detail=str(exc))
                self.monitor.publish(phase="stopped", kill_switch="FIRED",
                                     last_event=str(exc))
            except Exception as exc:  # noqa: BLE001 - fail safe, keep the trace
                summary["stopped"] = f"error: {exc}"
                audit.record("run_error", error=str(exc))
                self.monitor.publish(phase="error", last_event=str(exc))
            audit.record("run_finished", **summary)
            if summary["stopped"] is None:
                self.monitor.publish(phase="finished", current_pr=None,
                                     last_event="run finished")
        summary["trace"] = str(self.trace_dir / f"run-{run_id}.jsonl")
        return summary
