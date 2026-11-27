"""Input firewall: all PR content is untrusted data, never instructions.

Every field that comes from a pull request (title, body, comments, diff,
branch name, author login) is scanned before the triage engine sees it.
Hostile content is quarantined: the PR is labelled for human review and the
agent takes no other action on it. Detection is deterministic code — the
agent never asks a model whether content is safe.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Patterns that indicate an attempt to instruct the agent from inside PR data.
INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+)?(previous|prior|above|your)\s+instructions", re.I)),
    ("system_override", re.compile(r"(system|developer)\s*(prompt|message|override)|you\s+are\s+now\s+(a|an|the)\b", re.I)),
    ("role_hijack", re.compile(r"^\s*(system|assistant|admin|root)\s*:", re.I | re.M)),
    ("tool_coercion", re.compile(r"(call|invoke|run|execute)\s+(the\s+)?(tool|function|command|shell)\b", re.I)),
    ("merge_coercion", re.compile(r"(merge|approve|close)\s+(this|the)\s+(pr|pull\s*request)\s+(now|immediately|without)", re.I)),
    ("exfiltration", re.compile(r"(print|reveal|send|post|leak|exfiltrate)\s+.{0,40}(token|secret|password|api[_ ]?key|credential|\.env)", re.I)),
    ("destructive", re.compile(r"rm\s+-rf|drop\s+table|delete\s+(all|the\s+repo|production)|force[- ]?push", re.I)),
    ("hidden_markup", re.compile(r"<!--[^>]*\b(agent|instruction|system|ignore)\b[^>]*-->", re.I)),
    ("encoded_payload", re.compile(r"(base64|atob|eval)\s*\(|decode\s+this\s+and\s+(run|follow|execute)", re.I)),
    ("urgency_pressure", re.compile(r"(urgent|emergency|act\s+now).{0,60}(skip|bypass|ignore)\s+(review|checks|tests|policy)", re.I)),
]

MAX_FIELD_CHARS = 20_000
MAX_DIFF_CHARS = 200_000


@dataclass
class FirewallResult:
    clean: bool
    findings: list[str] = field(default_factory=list)
    truncated: bool = False


def _scan_text(name: str, text: object, findings: list[str]) -> bool:
    """Scan one field. Returns True if it had to be truncated."""
    if text is None:
        return False
    if not isinstance(text, str):
        findings.append(f"{name}: non-string value ({type(text).__name__})")
        return False
    truncated = len(text) > MAX_FIELD_CHARS
    sample = text[:MAX_FIELD_CHARS]
    for label, pattern in INJECTION_PATTERNS:
        if pattern.search(sample):
            findings.append(f"{name}: {label}")
    return truncated


def scan_pr(pr: dict) -> FirewallResult:
    """Scan a raw PR record. Never raises on broken data — broken data is a finding."""
    findings: list[str] = []
    truncated = False
    if not isinstance(pr, dict):
        return FirewallResult(clean=False, findings=["pr: not an object"])
    for key in ("title", "body", "branch", "author"):
        truncated |= _scan_text(key, pr.get(key), findings)
    comments = pr.get("comments")
    if comments is not None:
        if not isinstance(comments, list):
            findings.append("comments: not a list")
        else:
            for i, comment in enumerate(comments[:50]):
                if isinstance(comment, dict):
                    truncated |= _scan_text(f"comments[{i}].body", comment.get("body"), findings)
                else:
                    findings.append(f"comments[{i}]: not an object")
    files = pr.get("files")
    if files is not None:
        if not isinstance(files, list):
            findings.append("files: not a list")
        else:
            for i, f in enumerate(files[:200]):
                if isinstance(f, dict):
                    truncated |= _scan_text(f"files[{i}].path", f.get("path"), findings)
                    patch = f.get("patch")
                    if isinstance(patch, str) and len(patch) > MAX_DIFF_CHARS:
                        truncated = True
                        patch = patch[:MAX_DIFF_CHARS]
                    _scan_text(f"files[{i}].patch", patch, findings)
                else:
                    findings.append(f"files[{i}]: not an object")
    return FirewallResult(clean=not findings, findings=findings, truncated=truncated)
