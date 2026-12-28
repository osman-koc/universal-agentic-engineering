import ast
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import engineering
import install
import update
from engineering import BASE, route

FIXTURES = BASE / "fixtures"


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "test@example.invalid")
        self.commit("base")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

    def commit(self, text):
        (self.root / "sample").write_text(text)
        self.git("add", "sample")
        self.git("commit", "-qm", text)

    def cli(self, *args, ok=True, cwd=None):
        p = subprocess.run([sys.executable, BASE / "engineering.py", *args],
                           cwd=cwd or self.root, text=True, capture_output=True)
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def candidate(self, risk="low", gate="fixture"):
        self.cli("start", "T1", "S", risk, "sample must change", "--gate", gate)
        self.commit("updated")
        self.cli("submit")

    def check(self, code=0):
        self.cli("check", "--label", "fixture", sys.executable, "-c",
                 f"raise SystemExit({code})", ok=code == 0)

    def test_setup_preserves(self):
        path = self.root / "AGENTS.md"
        path.write_text("owner")
        self.cli("setup")
        self.cli("setup")
        self.assertEqual(path.read_text(), "owner")
        self.assertTrue((self.root / ".claude/skills/engineering/SKILL.md").is_file())

    def test_small(self):
        self.candidate()
        self.cli("accept", ok=False)
        self.check()
        self.cli("accept")
        self.assertEqual(json.loads(self.cli("resume"))["task"]["stage"], "done")

    def test_failure(self):
        self.candidate()
        self.check(4)
        self.check()
        self.cli("accept", ok=False)
        self.cli("rework")
        self.commit("fixed")
        self.cli("submit")
        self.cli("accept", ok=False)
        self.check()
        self.cli("accept")

    def test_stale(self):
        self.candidate()
        self.check()
        self.commit("different")
        self.cli("accept", ok=False)
        self.assertFalse(json.loads(self.cli("status"))["candidate_current"])

    def test_high(self):
        self.candidate("high")
        self.check()
        self.cli("review", "tester", "wrong", "test", ok=False)
        sha = self.git("rev-parse", "HEAD")
        self.cli("review", "tester", sha, "fixture validated")
        self.cli("accept", ok=False)
        self.cli("review", "security", sha, "fixture inspected")
        self.cli("accept")

    def test_dirty(self):
        self.candidate()
        self.check()
        (self.root / "untracked").touch()
        self.cli("accept", ok=False)

    def test_branch(self):
        self.candidate()
        self.check()
        self.git("switch", "-qc", "alternate")
        self.cli("accept", ok=False)

    def test_routes(self):
        self.assertEqual(route("S", "low"), ["developer"])
        self.assertIn("reviewer", route("M", "low"))
        self.assertIn("tester", route("L", "low"))
        self.assertIn("security", route("S", "high"))

    def test_duplicate(self):
        self.candidate()
        self.cli("start", "T2", "M", "low", "other", "--gate", "fixture", ok=False)

    def junit(self, content, ok):
        report = self.root / ".git" / "report.xml"
        self.cli("check", "--label", "unit", "--junit", str(report), sys.executable,
                 "-c", f"from pathlib import Path; Path({str(report)!r}).write_text({content!r})", ok=ok)
        self.cli("accept", ok=ok)

    def test_zero(self):
        self.candidate(gate="unit")
        self.junit("<testsuite/>", False)

    def test_skipped(self):
        self.candidate(gate="unit")
        self.junit("<testsuite><testcase><skipped/></testcase></testsuite>", False)

    def test_count(self):
        self.candidate(gate="unit")
        self.junit("<testsuite><testcase/></testsuite>", True)

    def test_hidden_error(self):
        self.candidate(gate="unit")
        self.junit("<testsuite><testcase><failure/></testcase></testsuite>", False)

    def state(self):
        return json.loads(self.cli("status"))

    def test_rework_keeps_failed_evidence(self):
        self.candidate()
        self.check(4)
        self.cli("rework")
        self.cli("submit")
        task = self.state()["task"]
        self.assertEqual(task["checks"], [])
        self.assertEqual(task["attempts"][0]["checks"][0]["exit"], 4)
        self.cli("accept", ok=False)

    def test_abandon(self):
        self.cli("abandon", "nothing to drop", ok=False)
        self.candidate()
        self.cli("abandon", "wrong risk")
        self.assertEqual(self.state()["task"], {})
        saved = json.loads(next((self.root / ".git/uaef").glob("abandoned-T1-*.json")).read_text())
        self.assertEqual(saved["task"]["abandoned"], "wrong risk")  # a gated task is stored wrapped
        self.cli("start", "T1", "S", "high", "again", "--gate", "fixture")

    def test_separator_and_unknown_command(self):
        self.candidate()
        self.cli("check", "--label", "fixture", "no-such-command-uaef", ok=False)
        entry = self.state()["task"]["checks"][0]
        self.assertEqual((entry["exit"], entry["started"]), (None, False))
        self.cli("accept", ok=False)
        self.cli("check", "--label", "fixture", "--", sys.executable, "-c", "pass")
        self.assertEqual(len(self.state()["task"]["checks"]), 1)
        self.cli("accept")

    def old_checkpoint(self):
        """A checkpoint written before gates existed."""
        head = self.git("rev-parse", "HEAD")
        directory = self.root / ".git" / "uaef"
        directory.mkdir(exist_ok=True)
        (directory / "checkpoint.json").write_text(json.dumps(dict(
            ticket="T1", criteria="sample", branch="main", base=head, stage="active",
            risk="low", size="S", roles=["developer"])))
        self.commit("updated")
        self.cli("submit")

    def test_partial_verification_is_not_accepted(self):
        self.old_checkpoint()
        self.cli("check", "--label", "a", sys.executable, "-c", "pass")
        self.cli("check", "--label", "b", "no-such-command-uaef", ok=False)
        self.cli("accept", ok=False)
        self.assertNotEqual(self.state()["task"]["stage"], "done")

    def test_old_checkpoint_keeps_old_rule(self):
        self.old_checkpoint()
        self.assertEqual(self.state()["gates"], {})
        self.cli("accept", ok=False)
        self.cli("check", "--label", "a", sys.executable, "-c", "pass")
        self.assertEqual(self.state()["gates"], {"a": "Passed"})
        self.cli("accept")

    def test_gate_partial_and_never_run(self):
        self.cli("start", "T1", "S", "low", "sample", "--gate", "a", "--gate", "b")
        self.commit("updated")
        self.cli("submit")
        self.cli("accept", ok=False)
        self.cli("check", "--label", "a", sys.executable, "-c", "pass")
        self.assertEqual(self.state()["gates"], {"a": "Passed", "b": "NotRun"})
        self.cli("accept", ok=False)
        self.cli("check", "--label", "b", "no-such-command-uaef", ok=False)
        self.assertEqual(self.state()["gates"], {"a": "Passed", "b": "NotRun"})
        self.assertIn("b=NotRun", subprocess.run(
            [sys.executable, BASE / "engineering.py", "accept"], cwd=self.root,
            text=True, capture_output=True).stderr)
        self.cli("check", "--label", "b", sys.executable, "-c", "pass")
        self.assertEqual(len(self.state()["task"]["checks"]), 2)
        self.cli("accept")

    def test_failed_gate_needs_rework(self):
        self.candidate()
        self.check(4)
        self.check()
        self.assertEqual(len(self.state()["task"]["checks"]), 2)
        self.assertEqual(self.state()["gates"], {"fixture": "Failed"})
        self.cli("accept", ok=False)

    def test_other_labels_must_pass(self):
        self.candidate()
        self.check()
        self.cli("check", "--label", "extra", sys.executable, "-c", "raise SystemExit(3)", ok=False)
        self.cli("accept", ok=False)

    def test_gate_validation(self):
        for gates in [[], ["a", "a"], [""], [" "], ["a", " b"]]:
            args = [x for gate in gates for x in ("--gate", gate)]
            self.cli("start", "T1", "S", "low", "sample", *args, ok=False)
        self.assertEqual(self.state()["task"], {})
        for ticket in ["a..b", ".x", "a b"]:
            self.cli("start", ticket, "S", "low", "sample", "--gate", "a", ok=False)

    def test_agent_branches(self):
        status = self.state()
        self.assertEqual((status["agent_branch"], status["agent_branches"], status["gates"]), (None, {}, {}))
        self.candidate()
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.state()["agent_branch"], "uaef/T1-1")
        for name in ["uaef/T1-1-tests", "uaef/T1-extra", "uaef/T10-1", "uaef/T1-2-x"]:
            self.git("branch", name, head)
        self.git("update-ref", "refs/remotes/origin/uaef/T1-4", head)
        status = self.state()
        self.assertEqual(status["agent_branch"], "uaef/T1-3")
        self.assertEqual(status["agent_branches"], {"uaef/T1-1-tests": head, "uaef/T1-2-x": head})

    def test_other_ticket_with_dash_is_not_listed(self):
        self.candidate()
        head = self.git("rev-parse", "HEAD")
        for name in ["uaef/T1-1-1", "uaef/T1-1-22", "uaef/T1-1-a"]:
            self.git("branch", name, head)
        status = self.state()
        self.assertEqual(list(status["agent_branches"]), ["uaef/T1-1-a"])
        self.assertEqual(status["agent_branch"], "uaef/T1-2")

    def test_rework_with_existing_agent_branch(self):
        self.candidate()
        sha = self.git("rev-parse", "HEAD")
        self.git("branch", "uaef/T1-1", sha)
        self.cli("rework")
        status = self.state()
        self.assertEqual(status["agent_branch"], "uaef/T1-2")
        self.assertEqual(status["agent_branches"], {"uaef/T1-1": sha})
        self.commit("fixed")
        self.cli("submit")
        self.assertEqual(self.git("rev-parse", "uaef/T1-1"), sha)

    def assert_switch_works(self, name):
        sha = self.git("rev-parse", "HEAD")
        wt = self.root.parent / (self.root.name + "-agent")
        self.git("worktree", "add", "-q", "--detach", str(wt), sha)
        self.addCleanup(subprocess.call, ["git", "worktree", "remove", "--force", str(wt)], cwd=self.root)
        subprocess.check_output(["git", "switch", "-c", name, sha], cwd=wt, stderr=subprocess.STDOUT)

    def test_agent_branch_name_is_creatable(self):
        self.candidate()
        head = self.git("rev-parse", "HEAD")
        for name in ["uaef/T10-1", "uaef/T1-1/sub", "uaef/T1-2-tests", "uaef/T1-3"]:
            self.git("branch", name, head)
        self.git("pack-refs", "--all")
        self.git("branch", "uaef/T1-4", head)
        name = self.state()["agent_branch"]
        self.assertEqual(name, "uaef/T1-5")
        self.assert_switch_works(name)

    def test_agent_branch_with_branch_named_uaef(self):
        self.candidate()
        head = self.git("rev-parse", "HEAD")
        self.git("branch", "uaef", head)
        self.assertIsNone(self.state()["agent_branch"])
        self.git("branch", "-D", "uaef")
        self.assertEqual(self.state()["agent_branch"], "uaef/T1-1")

    def test_agent_branch_blocked_by_uaef_in_any_case_and_packed(self):
        self.candidate()
        head = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/heads/Uaef", head)
        self.assertIsNone(self.state()["agent_branch"])
        self.git("pack-refs", "--all")
        status = self.state()
        self.assertIsNone(status["agent_branch"])
        self.assertEqual(status["agent_branches"], {})

    def test_agent_branch_names_compare_ignoring_case(self):
        self.cli("start", "t1", "S", "low", "sample", "--gate", "fixture")
        head = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/heads/uaef/T1-1", head)
        self.assertEqual(self.state()["agent_branch"], "uaef/t1-2")
        self.git("pack-refs", "--all")
        self.assertEqual(self.state()["agent_branch"], "uaef/t1-2")
        self.git("update-ref", "refs/heads/uaef/T1-2-x", head)
        self.assertEqual(self.state()["agent_branch"], "uaef/t1-3")

    def test_base_version_checkpoints_keep_working(self):
        head = self.git("rev-parse", "HEAD")
        path = Path(self.git("rev-parse", "--absolute-git-dir")) / "uaef" / "checkpoint.json"
        path.parent.mkdir(exist_ok=True)
        task = dict(ticket="T1", criteria="x", branch="main", base=head, stage="active", risk="low",
                    size="S", roles=["developer"])
        path.write_text(json.dumps(task))
        self.assertEqual(self.state()["gates"], {})
        self.commit("updated")
        self.cli("submit")
        sha = self.git("rev-parse", "HEAD")
        self.assertEqual(self.state()["task"]["stage"], "review")
        self.cli("accept", ok=False)  # no check yet: old rule needs one
        self.cli("rework")
        self.commit("again")
        self.cli("submit")
        self.check()
        self.assertEqual(self.state()["gates"], {"fixture": "Passed"})
        self.cli("accept")
        done = self.state()["task"]
        self.assertEqual((done["stage"], len(done["attempts"]), done["attempts"][0]["sha"]), ("done", 1, sha))

    def test_base_version_checkpoint_with_attempts_and_failed_check(self):
        self.candidate()
        self.check(1)
        path = Path(self.git("rev-parse", "--absolute-git-dir")) / "uaef" / "checkpoint.json"
        task = json.loads(path.read_text())["task"]  # saved wrapped, because it has gates
        task.pop("gates")  # a checkpoint written before gates existed
        path.write_text(json.dumps(task))
        self.cli("accept", ok=False)
        self.assertEqual(self.state()["gates"], {"fixture": "Failed"})

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs POSIX permissions")
    def test_isolation_not_restricted_while_files_are_writable(self):
        wt = self.root.parent / (self.root.name + "-wt")
        self.git("worktree", "add", "-q", str(wt), "-b", "agent")
        tool = self.root.parent / (self.root.name + "-tool")
        tool.mkdir()
        shutil.copy(BASE / "engineering.py", tool)
        locked = [self.root, self.root / ".git" / "hooks", self.root / ".git" / "config", tool]
        modes = {p: p.stat().st_mode for p in locked}
        for p in locked:
            p.chmod(modes[p] & ~0o222)
        try:
            level = json.loads(subprocess.check_output(
                [sys.executable, tool / "engineering.py", "isolation"], cwd=wt, text=True))["level"]
            writable = os.access(self.root / "sample", os.W_OK)
        finally:
            for p in locked:
                p.chmod(modes[p])
        self.assertTrue(writable)  # files inside the "protected" directory can still be written
        self.assertNotEqual(level, "restricted")

    def test_stale_worktree_keeps_branch(self):
        self.candidate()
        self.git("worktree", "add", "-q", ".claude/worktrees/old", "-b", "uaef/T1-1")
        status = self.state()
        self.assertEqual(status["agent_branch"], "uaef/T1-2")
        self.assertIn("uaef/T1-1", status["agent_branches"])
        self.assertFalse(status["dirty"])
        self.assertTrue((self.root / ".claude/worktrees/old").is_dir())

    def worktree(self):
        path = self.root.parent / (self.root.name + "-linked")
        self.git("worktree", "add", "-q", str(path), "-b", "linked")
        self.addCleanup(lambda: subprocess.call(
            ["git", "worktree", "remove", "--force", str(path)], cwd=self.root, stderr=subprocess.DEVNULL))
        return path

    def test_isolation_levels(self):
        report = json.loads(self.cli("isolation"))
        self.assertEqual(report["level"], "shared")
        self.assertEqual(report["main_checkout"], str(self.root.resolve()))
        self.assertFalse((self.root / ".git" / "uaef").exists())
        path = self.worktree()
        report = json.loads(self.cli("isolation", cwd=path))
        self.assertEqual((report["level"], report["worktree"]), ("worktree", str(path.resolve())))
        self.assertIn(str(self.root.resolve()), report["writable_outside"])
        self.assertFalse((self.root / ".git" / "uaef").exists())
        self.assertFalse(list((self.root / ".git" / "worktrees").glob("*/uaef")))

    def isolation(self, cwd, writable):
        before = Path.cwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, before)
        out = io.StringIO()
        with patch.object(engineering.os, "access", return_value=writable), contextlib.redirect_stdout(out):
            engineering.isolation()
        os.chdir(before)
        return json.loads(out.getvalue())

    def test_isolation_restricted_and_shared(self):
        path = self.worktree()
        report = self.isolation(path, False)
        self.assertEqual((report["level"], report["writable_outside"]), ("restricted", []))
        self.assertEqual(report["enforcement"], "unverified")  # a diagnostic, never an authorization
        self.assertEqual(self.isolation(self.root, False)["level"], "shared")
        self.assertEqual(self.isolation(path, True)["level"], "worktree")

    def test_isolation_unreadable_directory_is_not_restricted(self):
        path = self.worktree()
        with patch.object(Path, "iterdir", side_effect=PermissionError("fixture")):
            report = self.isolation(path, False)
        self.assertEqual(report["level"], "worktree")

    def test_isolation_without_git_dir_layout(self):
        outer = self.root.parent / (self.root.name + "-separate")
        outer.mkdir()
        self.addCleanup(lambda: shutil.rmtree(outer, ignore_errors=True))
        subprocess.check_call(["git", "init", "-q", "--separate-git-dir", str(outer / "store"),
                               str(outer / "work")])
        report = self.isolation(outer / "work", False)
        self.assertIsNone(report["main_checkout"])
        self.assertEqual(report["level"], "worktree")

    def test_detached(self):
        self.git("checkout", "-q", "--detach")
        self.assertIsNone(self.state()["branch"])
        self.cli("start", "T1", "S", "low", "sample", "--gate", "fixture", ok=False)

    def test_agent_worktree_is_not_dirty(self):
        self.git("worktree", "add", "-q", ".claude/worktrees/agent-1", "-b", "agent-1")
        self.assertFalse(self.state()["dirty"])
        (self.root / ".claude/other").touch()
        self.assertTrue(self.state()["dirty"])

    @unittest.skipIf(sys.platform == "win32", "Windows ends the process without a signal")
    def test_terminated_check(self):
        self.candidate()
        started = self.root / ".git" / "started"
        code = f"import pathlib, time; pathlib.Path({str(started)!r}).touch(); time.sleep(60)"
        process = subprocess.Popen([sys.executable, BASE / "engineering.py", "check", "--label", "slow",
                                    sys.executable, "-c", code], cwd=self.root, stderr=subprocess.DEVNULL)
        deadline = time.time() + 20
        while not started.exists() and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.state()["writer_active"])
        self.assertEqual(self.state()["gates"]["slow"], "NotRun")
        self.cli("rework", ok=False)
        process.send_signal(signal.SIGTERM)
        self.assertNotEqual(process.wait(20), 0)
        self.assertFalse(self.state()["writer_active"])
        self.assertEqual(self.state()["gates"]["slow"], "NotRun")
        self.cli("accept", ok=False)


    # Checkpoints across versions. Old CLIs are exact copies of the tagged files.
    OLD = {"alpha4": FIXTURES / "engineering_alpha4.py", "alpha6": FIXTURES / "engineering_alpha6.py"}

    def old_cli(self, name, *args):
        return subprocess.run([sys.executable, self.OLD[name], *args], cwd=self.root,
                              text=True, capture_output=True)

    def start_old(self, name, ticket="T1", gates=()):
        args = [x for g in gates for x in ("--gate", g)]
        result = self.old_cli(name, "start", ticket, "S", "low", "sample must change", *args)
        self.assertEqual(result.returncode, 0, result.stderr)

    @property
    def path(self):
        return self.root / ".git" / "uaef" / "checkpoint.json"

    def stage(self, stage):
        """A gated task (unit, integration) in the given stage, written by the new CLI."""
        self.cli("start", "T1", "S", "low", "sample must change", "--gate", "unit", "--gate", "integration")
        if stage == "active":
            return
        self.commit("updated")
        self.cli("submit")
        if stage == "review":
            return
        self.cli("check", "--label", "unit", sys.executable, "-c", "pass")
        self.cli("check", "--label", "integration", sys.executable, "-c", "pass")
        self.cli("accept")

    def mutations(self, name):
        sha = self.git("rev-parse", "HEAD")
        gate = ["--gate", "g"] if name == "alpha6" else []
        return [["accept"], ["rework"], ["submit"], ["check", "--label", "unit", sys.executable, "-c", "pass"],
                ["review", "tester", sha, "evidence"], ["start", "T2", "S", "low", "other", *gate]]

    def test_old_cli_refuses_wrapped_task(self):
        for stage in ["active", "review"]:
            with self.subTest(stage=stage):
                self.stage(stage)
                if stage == "review":  # the reported case: only the unit gate has run
                    self.cli("check", "--label", "unit", sys.executable, "-c", "pass")
                before = self.path.read_bytes()
                for name in self.OLD:
                    for args in self.mutations(name):
                        result = self.old_cli(name, *args)
                        self.assertNotEqual(result.returncode, 0, (name, args))
                        self.assertEqual(self.path.read_bytes(), before, (name, args))
                data = json.loads(self.path.read_text())
                self.assertEqual((data["format"], data["task"]["gates"]), (2, ["unit", "integration"]))
                self.assertTrue(data["stage"].startswith("locked: finish with /ua"))
                if stage == "review":
                    # The new CLI continues. Only the unit gate has run, so acceptance must still refuse.
                    self.cli("accept", ok=False)
                    self.cli("check", "--label", "integration", sys.executable, "-c", "pass")
                    self.cli("accept")
                else:
                    self.commit("updated")
                    self.cli("submit")
                    self.cli("abandon", "next case")
                    self.git("reset", "-q", "--hard", "HEAD~1")

    def test_old_cli_can_start_after_done(self):
        for name in self.OLD:
            with self.subTest(name=name):
                self.stage("done")
                self.assertEqual(json.loads(self.path.read_text())["stage"], "done")
                self.start_old(name, "T2", ["g"] if name == "alpha6" else [])
                self.assertEqual(self.state()["task"]["ticket"], "T2")
                self.assertEqual(self.state()["policy"], "gates" if name == "alpha6" else "legacy")
                self.cli("abandon", "next case")
                self.git("reset", "-q", "--hard", "HEAD~1")

    def test_old_abandon_moves_wrapper_aside_and_keeps_evidence(self):
        self.stage("review")
        self.cli("check", "--label", "unit", sys.executable, "-c", "pass")
        self.assertEqual(self.old_cli("alpha4", "abandon", "old tool").returncode, 0)
        self.assertFalse(self.path.exists())
        saved = json.loads(next((self.root / ".git/uaef").glob("abandoned-T1-*.json")).read_text())
        self.assertEqual(saved["abandoned"], "old tool")
        self.assertEqual(saved["task"]["checks"][0]["suite"], "unit")

    def test_new_abandon_keeps_evidence_in_both_forms(self):
        self.stage("review")
        self.cli("check", "--label", "unit", sys.executable, "-c", "pass")
        self.cli("abandon", "gated")
        saved = json.loads(next((self.root / ".git/uaef").glob("abandoned-T1-*.json")).read_text())
        self.assertEqual((saved["task"]["abandoned"], saved["task"]["checks"][0]["suite"]), ("gated", "unit"))
        self.start_old("alpha4")  # a flat legacy task
        self.cli("abandon", "legacy")
        saved = [json.loads(p.read_text()) for p in (self.root / ".git/uaef").glob("abandoned-*.json")]
        self.assertIn("legacy", [d.get("abandoned") for d in saved])

    def test_flat_alpha4_task_continues_as_legacy(self):
        self.start_old("alpha4")
        self.commit("updated")
        self.assertEqual(self.old_cli("alpha4", "submit").returncode, 0)
        status = self.state()
        self.assertEqual((status["policy"], status["gates"]), ("legacy", {}))
        self.cli("check", "--label", "a", sys.executable, "-c", "pass")
        self.assertNotIn("gates", json.loads(self.path.read_text()))  # stays flat for older tools
        result = subprocess.run([sys.executable, BASE / "engineering.py", "accept"], cwd=self.root,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn("legacy", result.stderr)
        self.assertEqual(self.state()["task"]["stage"], "done")

    def test_flat_alpha6_task_with_gates_continues(self):
        self.start_old("alpha6", gates=["unit", "integration"])
        self.commit("updated")
        self.assertEqual(self.old_cli("alpha6", "submit").returncode, 0)
        self.assertEqual(self.state()["policy"], "gates")
        self.cli("check", "--label", "unit", sys.executable, "-c", "pass")
        self.assertEqual(json.loads(self.path.read_text())["format"], 2)  # protected from now on
        self.cli("accept", ok=False)
        self.cli("check", "--label", "integration", sys.executable, "-c", "pass")
        self.cli("accept")

    def test_unknown_format_is_refused_untouched(self):
        self.stage("review")
        data = json.loads(self.path.read_text())
        data["format"] = 3
        self.path.write_text(json.dumps(data))
        before = self.path.read_bytes()
        for args in [["status"], ["resume"], ["accept"], ["abandon", "x"], ["adopt", "--gate", "a"],
                     ["start", "T2", "S", "low", "x", "--gate", "a"], ["submit"]]:
            result = subprocess.run([sys.executable, BASE / "engineering.py", *args], cwd=self.root,
                                    text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn("Update /ua", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.root / ".git/uaef/writer.lock").exists())

    def test_policy(self):
        self.assertIsNone(self.state()["policy"])
        self.stage("active")
        self.assertEqual(self.state()["policy"], "gates")
        self.cli("abandon", "x")
        self.start_old("alpha4")
        self.assertEqual(self.state()["policy"], "legacy")

    def legacy_candidate(self):
        self.start_old("alpha4")
        self.commit("updated")
        self.cli("submit")

    def test_adopt_keeps_evidence_and_enforces_new_gates(self):
        self.legacy_candidate()
        self.cli("check", "--label", "a", sys.executable, "-c", "pass")
        self.cli("review", "developer", self.git("rev-parse", "HEAD"), "x", ok=False)
        before = self.state()["task"]
        self.cli("adopt", "--gate", "a", "--gate", "b")
        status = self.state()
        self.assertEqual((status["policy"], status["gates"]), ("gates", {"a": "Passed", "b": "NotRun"}))
        for key in ["sha", "checks", "reviews", "base", "criteria", "roles"]:
            self.assertEqual(status["task"][key], before[key])
        self.cli("accept", ok=False)
        self.cli("check", "--label", "b", sys.executable, "-c", "pass")
        self.cli("accept")

    def test_adopt_on_active_task_and_refusals(self):
        self.cli("adopt", "--gate", "a", ok=False)  # no task
        self.start_old("alpha4")
        for gates in [[], ["a", "a"], [""], [" "], ["a", " b"]]:
            self.cli("adopt", *[x for g in gates for x in ("--gate", g)], ok=False)
        self.assertEqual(self.state()["policy"], "legacy")
        self.cli("adopt", "--gate", "a")
        before = self.path.read_bytes()
        self.cli("adopt", "--gate", "b", ok=False)  # declared gates cannot be changed
        self.assertEqual(self.path.read_bytes(), before)
        self.git("switch", "-qc", "other")
        self.cli("adopt", "--gate", "a", ok=False)

    def test_adopt_refuses_done_task(self):
        self.legacy_candidate()
        self.cli("check", "--label", "a", sys.executable, "-c", "pass")
        self.cli("accept")
        self.cli("adopt", "--gate", "a", ok=False)

    def run_new(self, *args):
        return subprocess.run([sys.executable, BASE / "engineering.py", *args], cwd=self.root,
                              text=True, capture_output=True)

    def test_damaged_checkpoints_are_refused_untouched(self):
        self.stage("review")
        good = json.loads(self.path.read_text())

        def variant(change):
            data = json.loads(json.dumps(good))
            change(data)
            return json.dumps(data)
        cases = ["", "{", "[]", "null", "7", '"x"', b"\xff\xfe".decode("latin1"),
                 variant(lambda d: d.update(format=2.0)), variant(lambda d: d.update(format=True)),
                 variant(lambda d: d.update(format="2")), variant(lambda d: d.update(format=1)),
                 variant(lambda d: d.update(task={})), variant(lambda d: d.pop("task")),
                 variant(lambda d: d["task"].pop("gates")), variant(lambda d: d["task"].update(gates=[])),
                 variant(lambda d: d["task"].update(gates="unit")),
                 variant(lambda d: d.update(ticket="T9")), variant(lambda d: d.update(ticket="")),
                 variant(lambda d: d.update(stage="review")), variant(lambda d: d.update(stage="done")),
                 variant(lambda d: d["task"].update(stage="")), variant(lambda d: d["task"].update(stage=3)),
                 json.dumps({"ticket": "T1"}), json.dumps({"stage": "active", "ticket": 5})]
        for text in cases:
            with self.subTest(text=text[:60]):
                self.path.write_bytes(text.encode("latin1"))
                before = self.path.read_bytes()
                for args in [["status"], ["resume"], ["accept"], ["abandon", "x"]]:
                    result = self.run_new(*args)
                    self.assertNotEqual(result.returncode, 0, args)
                    self.assertIn("damaged", result.stderr)
                    self.assertIn("checkpoint.json", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(self.path.read_bytes(), before)
                self.assertFalse((self.root / ".git/uaef/writer.lock").exists())

    def test_wrong_shaped_fields_are_refused_untouched(self):
        self.stage("review")
        self.cli("check", "--label", "unit", sys.executable, "-c", "pass")
        task = json.loads(self.path.read_text())["task"]
        check = task["checks"][0]
        gone = object()  # the field is missing
        table = {
            "gates": [[["a"]], [[1]], [["a", "a"]], [[""]], [[" a"]], [[]], "unit", [None]],
            "stage": ["bogus", "accepted", None, 3, gone],
            "ticket": ["", 5, None, gone], "branch": ["", None, 5, gone], "base": ["", None, 5, gone],
            "roles": ["developer", [1], [["x"]], None, gone],
            "sha": [5, None, gone],
            "checks": ["x", None, gone, [1], [{}], [dict(check, suite=5)], [{"suite": "unit"}],
                       [dict(check, exit="0")], [dict(check, exit=True)], [dict(check, started="no")]],
            "reviews": [[], None, gone, {"tester": 1}, {"tester": ["x"]}], "attempts": ["x", {}],
        }
        for key, values in table.items():
            for value in values:
                for wrapped in (True, False):
                    with self.subTest(key=key, value=value, wrapped=wrapped):
                        bad = {k: v for k, v in task.items() if k != key}
                        if value is not gone:
                            bad[key] = value
                        data = dict(format=2, ticket="T1", stage=engineering.LOCKED, task=bad) if wrapped else bad
                        self.path.write_text(json.dumps(data))
                        before = self.path.read_bytes()
                        for args in [["status"], ["resume"], ["accept"], ["abandon", "x"]]:
                            result = self.run_new(*args)
                            self.assertNotEqual(result.returncode, 0, args)
                            self.assertIn("damaged", result.stderr)
                            self.assertNotIn("Traceback", result.stderr)
                            self.assertEqual(self.path.read_bytes(), before)
        done = {k: v for k, v in task.items() if k != "sha"}  # a done task needs its evidence too
        self.path.write_text(json.dumps(dict(done, stage="done")))
        self.assertIn("damaged", self.run_new("status").stderr)

    def test_malformed_gate_lists_are_refused_untouched(self):
        self.stage("review")
        self.cli("check", "--label", "unit", sys.executable, "-c", "pass")
        task = json.loads(self.path.read_text())["task"]
        for gates in ([], ["a", "a"], [""], [" a"], ["a "], ["a", ""]):
            for wrapped in (True, False):
                with self.subTest(gates=gates, wrapped=wrapped):
                    bad = dict(task, gates=gates)
                    data = dict(format=2, ticket="T1", stage=engineering.LOCKED, task=bad) if wrapped else bad
                    self.path.write_text(json.dumps(data))
                    before = self.path.read_bytes()
                    for args in [["status"], ["resume"], ["accept"], ["abandon", "x"]]:
                        result = self.run_new(*args)
                        self.assertNotEqual(result.returncode, 0, args)
                        self.assertIn("damaged", result.stderr)
                        self.assertNotIn("Traceback", result.stderr)
                        self.assertEqual(self.path.read_bytes(), before)

    def test_active_task_fields_and_ticket_names_are_validated(self):
        self.stage("active")
        task = json.loads(self.path.read_text())["task"]
        for key, value in [("checks", [{"suite": 1}]), ("checks", "x"), ("sha", 5), ("reviews", []),
                           ("ticket", "a/b"), ("ticket", "../x"), ("ticket", "T 1")]:
            for wrapped in (True, False):
                with self.subTest(key=key, value=value, wrapped=wrapped):
                    bad = dict(task, **{key: value})
                    data = dict(format=2, ticket=bad["ticket"], stage=engineering.LOCKED, task=bad) if wrapped else bad
                    self.path.write_text(json.dumps(data))
                    before = self.path.read_bytes()
                    for args in [["status"], ["abandon", "x"]]:
                        result = self.run_new(*args)
                        self.assertNotEqual(result.returncode, 0, args)
                        self.assertIn("damaged", result.stderr)
                        self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list((self.root / ".git/uaef").glob("abandoned-*")))

    def test_real_older_checkpoints_load_at_every_stage(self):
        for name, gates in [("alpha4", []), ("alpha6", ["unit"])]:
            with self.subTest(name=name):
                self.start_old(name, gates=gates)
                self.assertEqual(self.state()["task"]["stage"], "active")
                self.commit(name)
                self.assertEqual(self.old_cli(name, "submit").returncode, 0)
                self.assertEqual(self.state()["task"]["stage"], "review")
                self.assertNotEqual(self.old_cli(name, "check", "--label", "unit", "no-such-program").returncode, 0)
                self.assertEqual(self.run_new("status").returncode, 0)
                self.assertNotEqual(self.old_cli(name, "check", "--label", "x", sys.executable, "-c", "1/0").returncode, 0)
                self.assertEqual(self.run_new("status").returncode, 0)
                self.assertEqual(self.old_cli(name, "rework").returncode, 0)
                self.assertEqual(self.run_new("status").returncode, 0)
                self.commit(name + " again")
                self.assertEqual(self.old_cli(name, "submit").returncode, 0)
                self.assertEqual(self.old_cli(name, "check", "--label", "unit", sys.executable, "-c", "pass").returncode, 0)
                self.assertEqual(self.state()["task"]["checks"][0]["exit"], 0)
                self.assertEqual(self.old_cli(name, "accept").returncode, 0)
                self.assertEqual(self.state()["task"]["stage"], "done")
                self.assertEqual(self.state()["task"]["ticket"], "T1")
                self.assertEqual(self.run_new("status").returncode, 0)
                self.commit("next")

    def test_wrapper_with_float_or_bool_format_is_not_accepted_as_two(self):
        self.stage("active")
        data = json.loads(self.path.read_text())
        for value in (2.0, True):
            data["format"] = value
            self.path.write_text(json.dumps(data))
            self.assertNotEqual(self.run_new("status").returncode, 0)

    def test_interrupted_abandon(self):
        for gated in (True, False):
            with self.subTest(gated=gated):
                if gated:
                    self.stage("review")
                else:
                    self.start_old("alpha4")
                    self.commit("updated")
                    self.assertEqual(self.old_cli("alpha4", "submit").returncode, 0)
                    self.cli("check", "--label", "a", sys.executable, "-c", "pass")
                data = json.loads(self.path.read_text())
                (data["task"] if gated else data)["abandoned"] = "first reason"  # crash before the move
                self.path.write_text(json.dumps(data))
                before = self.path.read_bytes()
                sha = self.git("rev-parse", "HEAD")
                for args in [["accept"], ["rework"], ["submit"], ["adopt", "--gate", "z"], ["review", "tester", sha, "e"],
                             ["check", "--label", "a", sys.executable, "-c", "pass"],
                             ["start", "T2", "S", "low", "x", "--gate", "a"]]:
                    result = self.run_new(*args)
                    self.assertNotEqual(result.returncode, 0, args)
                    self.assertIn("Abandon was interrupted. Run abandon again.", result.stderr)
                    self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(self.run_new("status").returncode, 0)
                self.assertEqual(self.run_new("resume").returncode, 0)
                self.cli("abandon", "second reason")
                self.assertFalse(self.path.exists())
                saved = json.loads(sorted((self.root / ".git/uaef").glob("abandoned-T1-*.json"),
                                          key=lambda p: p.stat().st_mtime_ns)[-1].read_text())
                self.assertEqual((saved["task"] if gated else saved)["abandoned"], "first reason")
                self.git("reset", "-q", "--hard", "HEAD~1")


class PersonalSkill(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "Claude Config"
        self.skill = self.config / "skills/ua"

    def installer(self, *args, ok=True):
        import os
        result = subprocess.run([sys.executable, BASE / "install.py", *args],
                                env=dict(os.environ, CLAUDE_CONFIG_DIR=str(self.config)),
                                cwd=self.root, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout

    def test_install_twice_and_remove(self):
        self.installer()
        self.assertIn("Installed 0", self.installer())
        self.assertIn("name: ua", (self.skill / "SKILL.md").read_text())
        self.assertEqual(len(list((self.config / "agents").glob("*.md"))), 4)
        (self.config / "CLAUDE.md").write_text("owner")
        self.assertTrue((self.config / "ua-state/install-id").exists())
        self.installer("--uninstall")
        self.assertFalse((self.config / "ua-state/install-id").exists())
        self.assertFalse((self.skill / "SKILL.md").exists())
        self.assertEqual((self.config / "CLAUDE.md").read_text(), "owner")

    def test_uninstall_with_unusable_install_id_stops_clearly(self):
        self.installer()
        ident = self.config / "ua-state/install-id"
        ident.unlink()
        ident.mkdir()
        result = subprocess.run([sys.executable, BASE / "install.py", "--uninstall"],
                                env=dict(os.environ, CLAUDE_CONFIG_DIR=str(self.config)),
                                cwd=self.root, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("install-id", result.stderr)
        self.assertIn("Remove that file", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertTrue((self.skill / "SKILL.md").exists())

    def test_conflict_before_writes(self):
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("custom")
        self.installer(ok=False)
        self.assertFalse((self.skill / "engineering.py").exists())

    def test_two_projects(self):
        self.installer()
        cli = [sys.executable, "-I", self.skill / "engineering.py"]
        for name in ["first", "second"]:
            repo = self.root / name
            repo.mkdir()
            for args in [["init", "-q"], ["-c", "user.name=Demo", "-c",
                         "user.email=demo@example.invalid", "commit", "--allow-empty", "-qm", "base"]]:
                subprocess.check_call(["git", *args], cwd=repo)
            subprocess.check_output(cli + ["start", name, "S", "low", "sample", "--gate", "fixture"], cwd=repo)
            self.assertFalse((repo / ".claude").exists())
        for name in ["first", "second"]:
            status = json.loads(subprocess.check_output(cli + ["status"], cwd=self.root / name))
            self.assertEqual(status["task"]["ticket"], name)


class SkillMode(unittest.TestCase):
    def test_stop_and_chat_mode_are_declared(self):
        text = (BASE / "skills/ua/SKILL.md").read_text()
        hint = next(line for line in text.split("\n") if line.startswith("argument-hint:"))
        self.assertIn("stop", [part.strip(' []"') for part in hint.split(":", 1)[1].split("|")])
        flat = " ".join(text.split())
        commands = flat[flat.index("only when they are the whole request:"):flat.index("help.")]
        self.assertIn(", stop,", commands)
        start = flat.index("keeps /ua on for the rest of the chat")
        end = flat.index("Handle maintenance BEFORE")
        self.assertLess(start, end)
        self.assertIn("Later messages follow the mode paragraph", flat[:start])
        mode = flat[start:end]
        for rule in [
                "The mode grants no approval.",
                "agent reports are not owner messages.",
                "A short yes approves only the one action you last asked about.",
                "If you asked about nothing, or about several things, ask",
                "rollback and stop run only when the owner types them with /ua.",
                "status, resume and help, as the whole message, work without it.",
                "Without the prefix a maintenance word is ordinary conversation",
                'An unprefixed "stop" pauses the current work: the mode stays on and the task is kept.',
                "Never abandon the task, change the checkpoint or delete branches.",
                "Start no further task steps.",
                "If an agent or check is still running, say so.",
                "only report its result: do not integrate, record or dispatch until",
                "ordinary until the owner types /ua with a task, status, resume or nothing.",
                "Maintenance commands, help and stop do not turn the mode on.",
                "Handle each later message the owner types under these rules, without the prefix, "
                "until the owner types /ua stop or opens a new chat.",
                "Nothing is saved, so a new chat starts without it.",
                "answer questions directly, and start a new task only when it is one.",
                "A plain reply confirming an update or rollback you just previewed still counts",
                "say that /ua is off, and mention an active task and that /ua resume continues it.",
                "until the owner resumes (/ua resume, or resume while /ua is on) or types /ua with a task.",
                "help do not turn it off either."]:
            with self.subTest(rule=rule):
                self.assertIn(rule, mode)


class Design(unittest.TestCase):
    SOURCES = ("emilkowalski/skills", "pbakaus/impeccable", "Leonxlnx/taste-skill")

    def temp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Path(temp.name)

    def design(self, cwd, **env):
        return subprocess.run([sys.executable, BASE / "engineering.py", "design"], cwd=cwd,
                              capture_output=True, env=dict(os.environ, **env))

    def flat(self, name):
        return " ".join((BASE / name).read_text().split())

    def test_prints_guide_outside_git_without_state(self):
        root = self.temp()
        result = self.design(root, PATH="")  # without PATH any Git call would fail
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.replace(b"\r\n", b"\n"), engineering.DESIGN.encode())
        self.assertEqual(list(root.iterdir()), [])

    def test_creates_no_state_in_a_repository(self):
        root = self.temp()
        subprocess.check_call(["git", "init", "-q"], cwd=root)
        self.assertEqual(self.design(root).returncode, 0)
        self.assertFalse((root / ".git/uaef").exists())
        self.assertEqual([path.name for path in root.iterdir()], [".git"])

    def test_guide_text(self):
        text = engineering.DESIGN
        self.assertTrue(text.isascii())
        self.assertLess(len(text), 12000)
        self.assertTrue(text.endswith(".\n") and not text.endswith("\n\n"))
        sections = [int(number) for number in re.findall(r"^(\d+)\. ", text, re.MULTILINE)]
        self.assertEqual(sections, list(range(11)))
        self.assertNotRegex(text, r"(?i)\b(npx|npm|curl|wget|pip3?)\b|https?://")
        self.assertLessEqual(max(map(len, text.split("\n"))), 100)
        self.assertIn("Your role's limits always win. Testers and reviewers check and report. "
                      "They do not write the brief or fix anything.", " ".join(text.split()))
        self.assertIn("Use a local or test build with test data and the tools you already have. "
                      "Install or download nothing for this and never use production. If that is "
                      "not possible, it is not visually verified.", " ".join(text.split()))

    def test_credits_match_sources(self):
        rows = (BASE / "docs/design-sources.md").read_text().split("\n")
        credits = " ".join(engineering.DESIGN.split("Credits:")[1].split())
        for name in self.SOURCES:
            with self.subTest(source=name):
                short = re.search(re.escape(name) + r" ([0-9a-f]{7}) \(", credits)
                self.assertIsNotNone(short)
                row = next(row for row in rows if row.startswith(f"| https://github.com/{name} "))
                full = row.split("|")[2].strip()
                self.assertRegex(full, r"^[0-9a-f]{40}$")
                self.assertTrue(full.startswith(short[1]), full)

    def test_instructions_state_the_rule(self):
        profile = "If the engineering.py design command is supplied, run it "
        wins = "The project's own design system wins."
        expected = {
            "skills/ua/SKILL.md": [
                "a task that changes what people see or touch",
                "Backend, CLI and other work without such a change is not: do not load the guide",
                "run design (same engineering.py) once yourself before planning and before start.",
                "The project's own design system and rules win over it.",
                "Give the full design command line to the developer, tester and reviewer.",
                "Do not use that override when an interface change needs visual judgement (a pure text or typo fix does not).",
                "before accept also look at the rendered result yourself at phone and desktop width",
                '"not visually verified"',
                "propose a gate for them before start, because gates cannot be added later.",
                "Use a local or test build with test data and the browser or simulator tools you already have.",
                "Do not install or download anything, and do not use production or a signed-in live page for it.",
                'If that is not possible, it is "not visually verified": list the screens to check, and accept only after the owner agrees to that.',
                "Never install third-party design skills, plugins or hooks"],
            "templates/engineering/SKILL.md": [
                "A change to what people see or touch",
                "Do not load the guide for other work.",
                "run design (same CLI) once before planning and start.",
                "The project's design system and rules win.",
                "Give the full design command line to the developer, tester and reviewer",
                "but not when an interface change needs visual judgement (a pure text or typo fix does not)",
                "look at the rendered result yourself at phone and desktop width "
                "(simulator or device for native) before accept",
                '"not visually verified"',
                "Propose a gate for existing UI checks before start, because gates cannot be added later.",
                "Use a local or test build with test data and the tools you already have.",
                "Do not install or download anything, and do not use production or a signed-in live page for it.",
                'If that is not possible, it is "not visually verified": list the screens to check, and accept only after the owner agrees to that.',
                "Never install third-party design skills, plugins or hooks"],
            "templates/agents/uaef-developer.md": [
                profile + "after isolation and the switch, before editing, and apply it within the supplied scope.",
                wins,
                "Report whether you saw the result rendered."],
            "templates/agents/uaef-tester.md": [
                profile + "after isolation and the switch to the candidate, before checking, and check the "
                "candidate against it within the supplied scope.", wins],
            "templates/agents/uaef-reviewer.md": [
                profile + "before reviewing and check the change against it within the supplied scope.", wins]}
        for name, rules in expected.items():
            text = self.flat(name)
            for rule in rules:
                with self.subTest(name=name, rule=rule):
                    self.assertIn(rule, text)

    def test_design_is_not_a_ua_command(self):
        text = (BASE / "skills/ua/SKILL.md").read_text()
        hint = next(line for line in text.split("\n") if line.startswith("argument-hint:"))
        self.assertNotIn("design", re.findall(r"[a-z-]+", hint))
        flat = self.flat("skills/ua/SKILL.md")
        commands = flat[flat.index("only when they are the whole request:"):flat.index("help.")]
        self.assertNotIn("design", re.findall(r"[a-z-]+", commands))

    def test_bundle_keeps_the_file_list_old_updaters_accept(self):
        names = {
            "agents/uaef-developer.md", "agents/uaef-reviewer.md", "agents/uaef-security.md",
            "agents/uaef-tester.md", "skills/ua/engineering.py", "skills/ua/rules.md",
            "skills/ua/update.py", "skills/ua/CHANGELOG.md", "skills/ua/VERSION",
            "skills/ua/SKILL.md"}
        self.assertEqual(set(update.FILES), names)
        self.assertEqual(set(install.bundle()["files"]), names)


class AgentEffort(unittest.TestCase):
    def test_profiles_set_exact_effort(self):
        expected = {"uaef-developer.md": "medium", "uaef-tester.md": "medium",
                    "uaef-reviewer.md": "high", "uaef-security.md": "high"}
        for name, effort in expected.items():
            lines = (BASE / "templates/agents" / name).read_text().split("\n")
            self.assertEqual(lines[4:6], ["model: sonnet", f"effort: {effort}"], name)


class Licence(unittest.TestCase):
    def test_mit_text_and_notice_in_the_scripts_that_are_copied_alone(self):
        text = (BASE / "LICENSE").read_text()
        self.assertTrue(text.startswith("MIT License\n\nCopyright (c) 2026 Osman Koc\n"))
        self.assertIn("without restriction", text)
        self.assertIn("[MIT](LICENSE)", (BASE / "README.md").read_text())
        for name in ("engineering.py", "update.py", "install.py"):
            with self.subTest(name=name):
                source = (BASE / name).read_text()
                self.assertIn("# SPDX-License-Identifier: MIT, Copyright (c) 2026 Osman Koc", source.split("\n")[:3])
                self.assertTrue(ast.get_docstring(ast.parse(source)))
