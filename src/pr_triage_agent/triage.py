"""Triage engine: deterministic first-pass review of a pull request.

The engine reads the diff and metadata and proposes actions (labels, a
summary comment, reviewer requests). It is deliberately deterministic:
identical input always yields identical triage, so judges can verify
behaviour without an API key. An optional LLM summary (see llm.py) can
enrich the comment text, but it never decides actions — the policy engine
does, in code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

RISKY_PATHS = re.compile(
    r"(auth|login|session|token|password|secret|credential|crypto|payment|billing|"
    r"migration|schema|\.github/workflows|Dockerfile|deploy|infra|terraform)",
    re.I,
)
SECRET_IN_DIFF = re.compile(
    r"(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"]{8,}['\"]|"
    r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}",
    re.I,
)
CODE_EXTS = {".py", ".js", ".ts", ".tsx", ".go", ".rs", ".java", ".rb", ".c", ".cpp", ".sh"}


@dataclass
class Triage:
    labels: list[str] = field(default_factory=list)
    summary: str = ""
    reviewers: list[str] = field(default_factory=list)
    risk: str = "low"  # low | medium | high
    reasons: list[str] = field(default_factory=list)


def _size_label(additions: int, deletions: int) -> str:
    total = additions + deletions
    if total <= 10:
        return "size:XS"
    if total <= 100:
        return "size:S"
    if total <= 400:
        return "size:M"
    if total <= 1000:
        return "size:L"
    return "size:XL"


def triage_pr(pr: dict, codeowners: dict[str, str] | None = None) -> Triage:
    """Triage one PR record. Tolerates broken data: missing fields degrade, never crash."""
    codeowners = codeowners or {}
    t = Triage()
    files = pr.get("files") if isinstance(pr.get("files"), list) else []
    additions = deletions = 0
    risky_files: list[str] = []
    secret_hits: list[str] = []
    has_tests = has_docs = has_code = False
    reviewers: set[str] = set()

    for f in files:
        if not isinstance(f, dict):
            continue
        path = f.get("path") if isinstance(f.get("path"), str) else ""
        additions += f.get("additions") if isinstance(f.get("additions"), int) else 0
        deletions += f.get("deletions") if isinstance(f.get("deletions"), int) else 0
        patch = f.get("patch") if isinstance(f.get("patch"), str) else ""
        if RISKY_PATHS.search(path):
            risky_files.append(path)
        if SECRET_IN_DIFF.search(patch):
            secret_hits.append(path)
        low = path.lower()
        if "test" in low or "spec" in low:
            has_tests = True
        if low.endswith((".md", ".rst", ".txt")) or low.startswith("docs/"):
            has_docs = True
        if any(low.endswith(ext) for ext in CODE_EXTS):
            has_code = True
        for prefix, owner in codeowners.items():
            if path.startswith(prefix):
                reviewers.add(owner)

    t.labels.append(_size_label(additions, deletions))

    if secret_hits:
        t.risk = "high"
        t.labels += ["triage:security", "triage:risky"]
        t.reasons.append(f"possible secret material in diff: {', '.join(secret_hits[:3])}")
    if risky_files:
        t.risk = "high" if t.risk == "high" else "medium"
        if "triage:risky" not in t.labels:
            t.labels.append("triage:risky")
        t.reasons.append(f"sensitive paths touched: {', '.join(risky_files[:3])}")
    if has_code and not has_tests:
        t.reasons.append("code changed without tests")
        if t.risk == "low":
            t.risk = "medium"
    if has_docs and not has_code:
        t.labels.append("triage:docs")
        t.reasons.append("documentation-only change")
    if has_tests:
        t.labels.append("triage:tests")
        t.reasons.append("includes tests")
    if not files:
        t.risk = "medium"
        t.reasons.append("no file data available (broken or empty PR payload)")

    if t.risk == "low" and has_tests:
        t.labels.append("triage:ready")
    else:
        t.labels.append("triage:needs-review")

    t.reviewers = sorted(reviewers)
    title = pr.get("title") if isinstance(pr.get("title"), str) else "(untitled)"
    lines = [
        f"**PR triage** — risk: **{t.risk}**, size: {additions + deletions} changed lines "
        f"across {len(files)} file(s).",
    ]
    if t.reasons:
        lines.append("Findings:")
        lines += [f"- {r}" for r in t.reasons]
    if t.reviewers:
        lines.append(f"Suggested reviewers: {', '.join('@' + r for r in t.reviewers)}")
    lines.append(f"Labels applied: {', '.join(t.labels)}")
    lines.append("_Automated first-pass triage. A human makes the merge decision._")
    t.summary = "\n".join(lines)
    _ = title
    return t
