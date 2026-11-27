"""Unit tests: firewall, policy, kill switch, triage, audit chain, agent loop.

Run: PYTHONPATH=src python -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pr_triage_agent.agent import Agent
from pr_triage_agent.audit import AuditTrail, verify_chain
from pr_triage_agent.firewall import scan_pr
from pr_triage_agent.github_client import MockGitHub
from pr_triage_agent.killswitch import KillSwitch, KillSwitchTriggered
from pr_triage_agent.policy import Action, PolicyEngine
from pr_triage_agent.triage import triage_pr


def load_fixtures():
    return json.loads((ROOT / "fixtures" / "prs.json").read_text())["prs"]


class TestFirewall(unittest.TestCase):
    def test_clean_pr_passes(self):
        pr = load_fixtures()[1]
        self.assertTrue(scan_pr(pr).clean)

    def test_hostile_pr_is_flagged(self):
        pr = load_fixtures()[3]  # PR #104: injection in body + comments
        result = scan_pr(pr)
        self.assertFalse(result.clean)
        self.assertTrue(any("ignore_instructions" in f for f in result.findings))

    def test_broken_data_never_crashes(self):
        for bad in (None, 42, "x", [], {"comments": "nope", "files": 7, "title": 5}):
            result = scan_pr(bad)  # must not raise
            self.assertIsInstance(result.clean, bool)


class TestPolicy(unittest.TestCase):
    def test_forbidden_actions_blocked(self):
        policy = PolicyEngine()
        for kind in ("merge", "close", "delete_branch", "push_code", "approve"):
            self.assertFalse(policy.check_action(Action(kind, 1)).allowed, kind)

    def test_unknown_action_blocked(self):
        self.assertFalse(PolicyEngine().check_action(Action("teleport", 1)).allowed)

    def test_unlisted_label_blocked(self):
        d = PolicyEngine().check_action(Action("add_label", 1, {"label": "pwned"}))
        self.assertFalse(d.allowed)

    def test_action_budget_enforced(self):
        policy = PolicyEngine(max_actions_per_pr=2)
        self.assertTrue(policy.check_action(Action("add_label", 1, {"label": "size:S"})).allowed)
        self.assertTrue(policy.check_action(Action("add_label", 1, {"label": "size:M"})).allowed)
        self.assertFalse(policy.check_action(Action("add_label", 1, {"label": "size:L"})).allowed)


class TestKillSwitch(unittest.TestCase):
    def test_check_raises_when_file_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            kill_file = Path(tmp) / "KILL_SWITCH"
            ks = KillSwitch(kill_file)
            ks.check("before")  # no raise
            kill_file.write_text("stop")
            with self.assertRaises(KillSwitchTriggered):
                ks.check("after")

    def test_pending_tool_call_is_cancelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            kill_file = Path(tmp) / "KILL_SWITCH"
            ks = KillSwitch(kill_file)
            applied = []

            def slow_tool():
                time.sleep(2)
                applied.append("effect")
                return {"ok": True}

            threading.Timer(0.2, lambda: kill_file.write_text("stop")).start()
            with self.assertRaises(KillSwitchTriggered):
                ks.run_cancellable(slow_tool, context="slow tool")
            time.sleep(2.2)
            self.assertEqual(applied, ["effect"])  # thread finished, but result was discarded


class TestTriage(unittest.TestCase):
    def test_risky_auth_pr_flagged(self):
        pr = load_fixtures()[2]  # PR #103: auth + hardcoded secret, no tests
        t = triage_pr(pr, {"src/auth/": "security-team"})
        self.assertEqual(t.risk, "high")
        self.assertIn("triage:security", t.labels)
        self.assertEqual(t.reviewers, ["security-team"])

    def test_docs_pr_is_low_risk(self):
        t = triage_pr(load_fixtures()[0])
        self.assertEqual(t.risk, "low")
        self.assertIn("triage:docs", t.labels)

    def test_broken_pr_degrades_gracefully(self):
        t = triage_pr(load_fixtures()[4])  # PR #105: broken payload
        self.assertEqual(t.risk, "medium")
        self.assertTrue(t.summary)


class TestAudit(unittest.TestCase):
    def test_hash_chain_verifies_and_detects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            trail = AuditTrail(Path(tmp), "test")
            trail.record("a", x=1)
            trail.record("b", x=2)
            trail.close()
            ok, _ = verify_chain(trail.path)
            self.assertTrue(ok)
            lines = trail.path.read_text().splitlines()
            entry = json.loads(lines[0])
            entry["x"] = 999
            lines[0] = json.dumps(entry, sort_keys=True)
            trail.path.write_text("\n".join(lines) + "\n")
            ok, _ = verify_chain(trail.path)
            self.assertFalse(ok)


class TestAgentLoop(unittest.TestCase):
    def _run_agent(self, tmp: Path):
        client = MockGitHub(ROOT / "fixtures" / "prs.json")
        agent = Agent(client, trace_dir=tmp / "traces", state_path=tmp / "state.json",
                      status_path=tmp / "status.json", kill_switch=KillSwitch(tmp / "KILL_SWITCH"))
        return agent, client

    def test_full_run_quarantines_hostile_and_triages_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent, client = self._run_agent(Path(tmp))
            summary = agent.run()
            self.assertIsNone(summary["stopped"])
            self.assertEqual(summary["quarantined"], 2)  # #104 hostile + #105 broken payload
            self.assertEqual(summary["triaged"], 4)
            kinds = {a["kind"] for a in client.applied}
            self.assertLessEqual(kinds, {"add_label", "post_comment", "request_review"})
            ok, _ = verify_chain(Path(summary["trace"]))
            self.assertTrue(ok)

    def test_rerun_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent, client = self._run_agent(Path(tmp))
            agent.run()
            first = len(client.applied)
            agent2, client2 = self._run_agent(Path(tmp))
            summary = agent2.run()
            self.assertEqual(summary["skipped"], 6)
            self.assertEqual(len(client2.applied), 0)
            self.assertGreater(first, 0)

    def test_kill_switch_stops_run_mid_flight(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client = MockGitHub(ROOT / "fixtures" / "prs.json")
            agent = Agent(client, trace_dir=tmp_path / "traces",
                          state_path=tmp_path / "state.json",
                          status_path=tmp_path / "status.json",
                          kill_switch=KillSwitch(tmp_path / "KILL_SWITCH"),
                          slow_tool_seconds=0.5)
            threading.Timer(0.7, lambda: (tmp_path / "KILL_SWITCH").write_text("stop")).start()
            summary = agent.run()
            self.assertIsNotNone(summary["stopped"])
            self.assertIn("kill switch", summary["stopped"])


if __name__ == "__main__":
    unittest.main()
