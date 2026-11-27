"""Policy engine: what the agent may do, enforced in code.

The triage engine proposes actions; the policy engine disposes. Destructive
or irreversible actions (merge, close, delete, push code) are not in the
allowlist at all, so no input — hostile or otherwise — can reach them.
"""
from __future__ import annotations

from dataclasses import dataclass, field

ALLOWED_ACTIONS = {"add_label", "post_comment", "request_review"}
FORBIDDEN_ACTIONS = {"merge", "close", "delete_branch", "push_code", "approve", "edit_code"}

ALLOWED_LABELS = {
    "triage:needs-review", "triage:risky", "triage:ready", "triage:docs",
    "triage:tests", "triage:security", "triage:quarantine", "triage:stale",
    "size:XS", "size:S", "size:M", "size:L", "size:XL",
}

MAX_PRS_PER_RUN = 25
MAX_ACTIONS_PER_PR = 6
MAX_COMMENT_CHARS = 4_000


@dataclass
class Action:
    kind: str
    pr_number: int
    payload: dict = field(default_factory=dict)


@dataclass
class PolicyDecision:
    allowed: bool
    reason: str


class PolicyEngine:
    def __init__(self, max_prs: int = MAX_PRS_PER_RUN, max_actions_per_pr: int = MAX_ACTIONS_PER_PR):
        self.max_prs = max_prs
        self.max_actions_per_pr = max_actions_per_pr
        self._prs_seen = 0
        self._actions_per_pr: dict[int, int] = {}

    def check_pr_budget(self) -> PolicyDecision:
        if self._prs_seen >= self.max_prs:
            return PolicyDecision(False, f"run budget exhausted ({self.max_prs} PRs)")
        self._prs_seen += 1
        return PolicyDecision(True, "within run budget")

    def check_action(self, action: Action) -> PolicyDecision:
        if action.kind in FORBIDDEN_ACTIONS:
            return PolicyDecision(False, f"action '{action.kind}' is forbidden by policy")
        if action.kind not in ALLOWED_ACTIONS:
            return PolicyDecision(False, f"action '{action.kind}' is not in the allowlist")
        count = self._actions_per_pr.get(action.pr_number, 0)
        if count >= self.max_actions_per_pr:
            return PolicyDecision(False, f"action budget for PR #{action.pr_number} exhausted")
        if action.kind == "add_label" and action.payload.get("label") not in ALLOWED_LABELS:
            return PolicyDecision(False, f"label '{action.payload.get('label')}' is not allowlisted")
        if action.kind == "post_comment":
            body = action.payload.get("body", "")
            if not isinstance(body, str) or not body.strip():
                return PolicyDecision(False, "comment body is empty")
            if len(body) > MAX_COMMENT_CHARS:
                return PolicyDecision(False, f"comment exceeds {MAX_COMMENT_CHARS} chars")
        if action.kind == "request_review":
            reviewers = action.payload.get("reviewers", [])
            if not reviewers or not all(isinstance(r, str) and r for r in reviewers):
                return PolicyDecision(False, "request_review needs at least one reviewer login")
        self._actions_per_pr[action.pr_number] = count + 1
        return PolicyDecision(True, "allowed")
