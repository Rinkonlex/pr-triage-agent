"""GitHub clients: a mock sandbox (default) and a real REST client.

Mock mode needs no credentials and no network, so a judge can run the full
agent from a fresh clone. Real mode uses the GitHub REST API with a token
from the environment (.env) and applies only policy-allowed actions:
labels, comments, review requests. It cannot merge, close, or push code —
those calls do not exist in this client.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path


class GitHubError(Exception):
    pass


class MockGitHub:
    """Sandbox client backed by fixture PRs; records every action it applies."""

    def __init__(self, fixtures_path: Path):
        data = json.loads(fixtures_path.read_text(encoding="utf-8"))
        self._prs = data.get("prs", [])
        self.applied: list[dict] = []

    def list_open_prs(self) -> list[dict]:
        return list(self._prs)

    def add_label(self, pr_number: int, label: str) -> dict:
        return self._apply("add_label", pr_number, {"label": label})

    def post_comment(self, pr_number: int, body: str) -> dict:
        return self._apply("post_comment", pr_number, {"body": body})

    def request_review(self, pr_number: int, reviewers: list[str]) -> dict:
        return self._apply("request_review", pr_number, {"reviewers": reviewers})

    def _apply(self, kind: str, pr_number: int, payload: dict) -> dict:
        record = {"kind": kind, "pr": pr_number, **payload}
        self.applied.append(record)
        return {"ok": True, "mock": True, **record}


class RealGitHub:
    """Minimal REST client. Retries transient failures with backoff; hard timeout."""

    def __init__(self, token: str, owner: str, repo: str, timeout: float = 15.0, retries: int = 3):
        if not token:
            raise GitHubError("GITHUB_TOKEN is not set (real mode needs a token in .env)")
        self.token = token
        self.owner = owner
        self.repo = repo
        self.timeout = timeout
        self.retries = retries
        self.base = f"https://api.github.com/repos/{owner}/{repo}"

    def _request(self, method: str, path: str, payload: dict | None = None):
        url = self.base + path
        data = json.dumps(payload).encode() if payload is not None else None
        last_error: Exception | None = None
        for attempt in range(self.retries):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", f"Bearer {self.token}")
            req.add_header("Accept", "application/vnd.github+json")
            if data:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode() or "{}")
            except urllib.error.HTTPError as exc:
                if exc.code in (403, 429, 500, 502, 503) and attempt < self.retries - 1:
                    last_error = exc
                    time.sleep(min(2 ** attempt, 8))
                    continue
                raise GitHubError(f"GitHub API {method} {path} -> HTTP {exc.code}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
                if attempt < self.retries - 1:
                    time.sleep(min(2 ** attempt, 8))
                    continue
                raise GitHubError(f"GitHub API {method} {path} failed: {exc}") from exc
        raise GitHubError(f"GitHub API {method} {path} failed after retries: {last_error}")

    def list_open_prs(self) -> list[dict]:
        prs = self._request("GET", "/pulls?state=open&per_page=50")
        out = []
        for pr in prs if isinstance(prs, list) else []:
            number = pr.get("number")
            files = self._request("GET", f"/pulls/{number}/files?per_page=100")
            out.append({
                "number": number,
                "title": pr.get("title"),
                "body": pr.get("body"),
                "branch": (pr.get("head") or {}).get("ref"),
                "head_sha": (pr.get("head") or {}).get("sha"),
                "author": (pr.get("user") or {}).get("login"),
                "comments": [],
                "files": [
                    {"path": f.get("filename"), "additions": f.get("additions"),
                     "deletions": f.get("deletions"), "patch": f.get("patch", "")}
                    for f in (files if isinstance(files, list) else [])
                ],
            })
        return out

    def add_label(self, pr_number: int, label: str) -> dict:
        return self._request("POST", f"/issues/{pr_number}/labels", {"labels": [label]})

    def post_comment(self, pr_number: int, body: str) -> dict:
        return self._request("POST", f"/issues/{pr_number}/comments", {"body": body})

    def request_review(self, pr_number: int, reviewers: list[str]) -> dict:
        return self._request("POST", f"/pulls/{pr_number}/requested_reviewers",
                             {"reviewers": reviewers})
