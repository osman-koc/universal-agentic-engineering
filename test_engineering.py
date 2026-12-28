import ast
import contextlib
import hashlib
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


def plain_signals():
    """In a new test process: no signal is ignored, whatever started the tests (nohup, a shell job)."""
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        signal.signal(getattr(signal, name), signal.SIG_DFL)


class Workflow(unittest.TestCase):
    PASS = [sys.executable, "-c", "pass"]
    # Locked commands whose outcome a test sets through a file, because the command itself is fixed.
    CODE = [sys.executable, "-c", "import pathlib; raise SystemExit(int(pathlib.Path('.git/code').read_text()))"]
    JUNIT = [sys.executable, "-c", "import shutil, sys; shutil.copyfile('.git/content', sys.argv[1])", "{junit}"]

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

    def candidate(self, risk="low", gate="fixture", command=None):
        self.cli("start", "T1", "S", risk, "sample must change", "--gate", gate)
        self.cli("gate", "--label", gate, *(command or self.CODE))
        self.commit("updated")
        self.cli("submit")

    def check(self, code=0):
        (self.root / ".git/code").write_text(str(code))
        self.cli("check", "--label", "fixture", *self.CODE, ok=code == 0)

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
        self.review(self.record(), sha="wrong", ok=False)
        self.review(self.record(), role="reviewer", ok=False)  # not a role of this task
        self.review(self.record())
        self.assertIn("security: missing", self.run_new("accept").stderr)
        self.review(self.record("security"), role="security")
        self.cli("accept")
        self.assertEqual(self.state()["task"]["reviews"], {"tester": "pass", "security": "pass"})

    def record(self, role="tester", **changes):
        """A complete passing review of HEAD. A change to None removes the field."""
        data = dict(verdict="pass", reviewed_sha=self.git("rev-parse", "HEAD"), checked=["criteria against the diff"],
                    files=["sample"], commands=[dict(command="tool -v", exit=0, result="3 passed")], findings=[])
        if role == "tester":
            data["test_proof"] = dict(method="base", detail="fails on the base commit")
        return {k: v for k, v in dict(data, **changes).items() if v is not None}

    def review(self, data, role="tester", sha=None, ok=True):
        source = self.root / ".git/review.json"
        source.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        before = self.path.read_bytes()
        result = self.run_new("review", role, sha or self.git("rev-parse", "HEAD"), str(source))
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertTrue(all(c == "\n" or c.isprintable() for c in result.stdout + result.stderr), result.stderr)
        if not ok:
            self.assertEqual(self.path.read_bytes(), before)
        return result.stdout + result.stderr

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
        (self.root / ".git/content").write_text(content)
        self.cli("check", "--label", "unit", "--junit", str(report), ok=ok)
        self.cli("accept", ok=ok)

    def test_zero(self):
        self.candidate(gate="unit", command=self.JUNIT)
        self.junit("<testsuite/>", False)

    def test_skipped(self):
        self.candidate(gate="unit", command=self.JUNIT)
        self.junit("<testsuite><testcase><skipped/></testcase></testsuite>", False)

    def test_count(self):
        self.candidate(gate="unit", command=self.JUNIT)
        self.junit("<testsuite><testcase/></testsuite>", True)

    def test_hidden_error(self):
        self.candidate(gate="unit", command=self.JUNIT)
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
        self.stage("review", by="alpha10", gates=["fixture"])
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
        self.stage("review", by="alpha10", gates=["a", "b"])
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
        task.pop("commands")
        task.pop("review_records")
        path.write_text(json.dumps(task))
        self.cli("accept", ok=False)
        self.assertEqual(self.state()["gates"], {"fixture": "Failed"})

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs POSIX permissions")
    def test_isolation_not_restricted_while_files_are_writable(self):
        wt = self.root.parent / (self.root.name + "-wt")
        self.git("worktree", "add", "-q", str(wt), "-b", "agent")
        self.addCleanup(shutil.rmtree, wt, ignore_errors=True)
        tool = self.root.parent / (self.root.name + "-tool")
        tool.mkdir()
        self.addCleanup(shutil.rmtree, tool, ignore_errors=True)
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
    OLD = {name: FIXTURES / f"engineering_{name}.py" for name in ("alpha4", "alpha6", "alpha10")}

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

    def stage(self, stage, by="new", gates=("unit", "integration")):
        """A gated task in the given stage, written by the new CLI or started by alpha.10."""
        if by == "new":
            self.cli("start", "T1", "S", "low", "sample must change", *[x for g in gates for x in ("--gate", g)])
            for label in gates:
                self.cli("gate", "--label", label, *self.PASS)
        else:
            self.start_old(by, gates=gates)
        if stage == "active":
            return
        self.commit(f"updated by {by} to {stage}")
        self.cli("submit")
        if stage == "review":
            return
        for label in gates:
            self.cli("check", "--label", label, *self.PASS)
        self.cli("accept")

    def mutations(self, name):
        sha = self.git("rev-parse", "HEAD")
        gate = ["--gate", "g"] if name != "alpha4" else []
        return [["accept"], ["rework"], ["submit"], ["check", "--label", "unit", sys.executable, "-c", "pass"],
                ["review", "tester", sha, "evidence"], ["start", "T2", "S", "low", "other", *gate]]

    def test_old_cli_refuses_wrapped_task(self):
        # Format 3 locks out every older version, format 2 (saved by alpha.10) those before alpha.7.
        for stage, by in [("active", "new"), ("review", "new"), ("active", "alpha10"), ("review", "alpha10")]:
            with self.subTest(stage=stage, by=by):
                self.stage(stage, by=by)
                if stage == "review":  # the reported case: only the unit gate has run
                    self.cli("check", "--label", "unit", *self.PASS)
                before = self.path.read_bytes()
                for name in [n for n in self.OLD if n != by]:
                    for args in self.mutations(name) + ([["abandon", "x"], ["status"]] if name == "alpha10" else []):
                        result = self.old_cli(name, *args)
                        self.assertNotEqual(result.returncode, 0, (name, args))
                        self.assertEqual(self.path.read_bytes(), before, (name, args))
                        self.assertNotIn("Traceback", result.stderr)
                data = json.loads(self.path.read_text())
                self.assertEqual((data["format"], data["task"]["gates"]),
                                 (3 if by == "new" else 2, ["unit", "integration"]))
                self.assertEqual(data["stage"], "locked: finish with /ua 6.0.0-alpha." + (
                    "11" if by == "new" else "7") + " or newer, or abandon")
                if stage == "review":
                    # The new CLI continues. Only the unit gate has run, so acceptance must still refuse.
                    self.cli("accept", ok=False)
                    self.cli("check", "--label", "integration", *self.PASS)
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
                if name == "alpha10":  # it reads the finished task as valid
                    status = json.loads(self.old_cli(name, "status").stdout)
                    self.assertEqual((status["policy"], status["gates"]),
                                     ("gates", {"unit": "Passed", "integration": "Passed"}))
                self.start_old(name, "T2", ["g"] if name != "alpha4" else [])
                self.assertEqual(self.state()["task"]["ticket"], "T2")
                self.assertEqual(self.state()["policy"], "gates" if name != "alpha4" else "legacy")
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
        data["format"] = 4
        self.path.write_text(json.dumps(data))
        before = self.path.read_bytes()
        for args in [["status"], ["resume"], ["accept"], ["abandon", "x"], ["adopt", "--gate", "a"],
                     ["gate", "--label", "unit", "x"], ["start", "T2", "S", "low", "x", "--gate", "a"], ["submit"]]:
            result = subprocess.run([sys.executable, BASE / "engineering.py", *args], cwd=self.root,
                                    text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn("Update /ua", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.root / ".git/uaef/writer.lock").exists())

    def test_policy(self):
        self.assertIsNone(self.state()["policy"])
        for by, policy in [("new", "commands"), ("alpha10", "gates")]:
            self.stage("active", by=by)
            self.assertEqual(self.state()["policy"], policy)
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

    # How a task is stored: flat and format 2 without commands (alpha.10 and older), format 3 with them.
    FORMS = {"flat": "alpha10", 2: "alpha10", 3: "new"}

    def stored(self, task, form):
        lock = {2: engineering.LOCKED, 3: engineering.LOCKED_COMMANDS}
        return task if form == "flat" else dict(format=form, ticket=task.get("ticket"), stage=lock[form], task=task)

    def sound(self, stage, check=False):
        """Form -> a task that loads in this form, so a case below fails for its own reason only."""
        tasks = {}
        for by in ("alpha10", "new"):
            self.stage(stage, by=by)
            if check:
                self.cli("check", "--label", "unit", *self.PASS)
            tasks[by] = json.loads(self.path.read_text())["task"]
            self.cli("abandon", "copied")
        found = {form: tasks[by] for form, by in self.FORMS.items()}
        for form, task in found.items():
            self.path.write_text(json.dumps(self.stored(task, form)))
            self.assertEqual(self.state()["task"], task)
        return found

    def assert_damaged(self, data, commands=(["status"], ["resume"], ["accept"], ["abandon", "x"])):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.path.write_bytes(raw)
        for args in commands:
            result = self.run_new(*args)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn("damaged", result.stderr)
            self.assertIn("checkpoint.json", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(self.path.read_bytes(), raw)
        self.assertFalse((self.root / ".git/uaef/writer.lock").exists())

    def test_error_messages_escape_untrusted_text_once(self):
        label = "a\x1b[2J\u202e\nGates passed \\x"
        shown = "a\\x1b[2J\\u202e\\nGates passed \\x"
        self.cli("start", "T1", "S", "low", "x", "--gate", label, "--gate", "b")
        self.commit("updated")
        results = [self.run_new("submit"), self.run_new("gate", "--label", "other", "x")]
        for name in (label, "b"):
            self.cli("gate", "--label", name, *self.PASS)
        self.cli("submit")
        results.append(self.run_new("accept"))
        self.path.write_text(json.dumps(dict(json.loads(self.path.read_text()), format=9)))
        for result in results:
            self.assertEqual(result.returncode, 1)
            self.assertIn(shown, result.stderr)
            self.assertEqual(result.stderr.count("\n"), 1)
            self.assertTrue(result.stderr.strip().isprintable(), result.stderr)
        for args in (["status", "x\x1b[2J"], ["x\x1b[2J"], ["start", "T", "\x1b[2J", "low", "x"], ["submit", "y" * 9000]):
            result = self.run_new(*args)  # argparse: usage and message
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("\x1b", result.stderr)
            self.assertLess(len(result.stderr), 5000)

    def test_error_messages_are_bounded_and_mark_the_cut(self):
        self.candidate("medium")
        self.check()
        huge = "k" * 400_000
        for data in [self.record(**{huge: 1}), self.record(files=[huge]), self.record(**{f"{n}{'k' * 300}": 1 for n in range(900)}),
                     json.dumps(self.record()).replace('"exit"', f'"{huge}": 1, "{huge}": 1, "exit"').encode()]:
            result = self.review(data, ok=False)
            self.assertLess(len(result), 5000)
            self.assertIn("characters cut]", result)
            self.assertIn("Run review-format", result)  # the end of the message survives
            if not isinstance(data, dict) or len(data) < 100:  # one name is cut on its own already
                self.assertLess(len(result), 700)
        self.review(self.record(findings=[dict(severity="high", status="open", text=huge)]))
        result = self.run_new("accept")
        self.assertIn("tester: open high kkk", result.stderr)
        self.assertLess(len(result.stderr), 5000)

    def test_a_message_is_cut_once_after_escaping(self):
        shown = engineering.failure("\u202e" * 5000)  # six characters each when escaped
        self.assertIn(f" [{30000 - 3500} characters cut] ", shown)
        self.assertEqual(len(shown), 3500 + len(f" [{30000 - 3500} characters cut] "))
        self.assertEqual(engineering.failure("x" * 3500), "x" * 3500)
        self.candidate("medium")
        self.check()
        finding = dict(severity="low", status="open", text="x" + "\u202e" * 20)
        self.review(self.record(findings=[finding] * 100))
        full = "Reviews not passed (100): " + "; ".join(["tester: open low x" + "\\u202e" * 20] * 100)
        stderr = self.run_new("accept").stderr
        self.assertIn(f" [{len(full) - 3500} characters cut] ", stderr)
        self.assertEqual(stderr.count("characters cut"), 1)
        self.assertLess(len(stderr), 3600)

    def test_blockers_start_with_the_worst(self):
        self.candidate("high")
        self.check()
        found = lambda level, text: dict(severity=level, status="open", text=text)
        self.review(self.record(findings=[found("low", f"minor {n} " + "x" * 90) for n in range(60)]
                                + [found("critical", "worst"), found("medium", "middling")]
                                + [found("low", f"minor {n} " + "x" * 90) for n in range(60)]))
        stderr = self.run_new("accept").stderr
        self.assertTrue(stderr.startswith("Reviews not passed (123): security: missing; tester: open critical worst; "
                                          "tester: open medium middling; tester: open low minor 0 "), stderr[:300])
        self.review(self.record("security", verdict="fail", findings=[found("high", "hole")]), role="security")
        self.review(self.record(findings=[found("critical", "y" * 5000), found("critical", "worst"),
                                          found("critical", "z" * 5000)]))
        stderr = self.run_new("accept").stderr
        self.assertTrue(stderr.startswith("Reviews not passed (5): security: verdict fail; tester: open critical yyy"))
        self.assertIn("; tester: open critical worst; ", stderr)  # a long finding is cut on its own
        self.assertTrue(stderr.endswith("; security: open high hole\n"), stderr[-100:])
        self.assertEqual(stderr.count("characters cut]"), 2)

    def test_accept_warnings_are_bounded_but_keep_the_commands(self):
        long = [sys.executable, "-c", "pass  # \u202e" + "c" * 5000]
        self.candidate("medium")
        self.cli("gate", "--label", "fixture", "--reason", "r" * 5000, *long)
        self.cli("check", "--label", "fixture")
        self.review(self.record(findings=[dict(severity="low", status="open", text="o" * 5000),
                                          dict(severity="critical", status="open", text="y" * 5000),
                                          dict(severity="critical", status="open", text="worst")]))
        self.review(self.record(findings=[dict(severity="low", status=status, text="t" * 5000, note="n")
                                          for status in ("waived", "tracked")]))
        result = self.run_new("accept")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stderr.strip().split("\n")
        self.assertEqual(len(lines), 4)
        for line in lines:
            self.assertIn("characters cut]", line)
            self.assertIn("status shows the full text", line)
        replaced = next(line for line in lines if "Replaced" in line)
        self.assertIn("same content: open critical yyy", replaced)
        self.assertIn("; open critical worst; open low ooo", replaced)  # each entry is cut on its own
        self.assertEqual((replaced.count("characters cut]"), replaced.count("status shows")), (2, 1))
        amended = next(line for line in lines if "Changed command" in line)
        self.assertIn(json.dumps(self.CODE), amended)
        self.assertIn(json.dumps(long, ensure_ascii=False).replace("\u202e", "\\u202e"), amended)
        for line in lines:
            self.assertLess(len(line), 2500 + (len(amended) if line is amended else 0))

    def test_deeply_nested_checkpoint_is_damaged(self):
        self.stage("review")
        data = json.loads(self.path.read_text())
        for depth in (60, 600, 900, 100_000):
            with self.subTest(depth=depth):
                raw = json.dumps(data)[:-1] + ', "more": ' + "[" * depth + "]" * depth + "}"
                self.assert_damaged(raw.encode())

    def test_damaged_checkpoints_are_refused_untouched(self):
        for text in ["", "{", "[]", "null", "7", '"x"', b"\xff\xfe".decode("latin1"),
                     json.dumps({"ticket": "T1"}), json.dumps({"stage": "active", "ticket": 5})]:
            with self.subTest(text=text[:60]):
                self.path.parent.mkdir(exist_ok=True)
                self.assert_damaged(text.encode("latin1"))
        self.path.unlink()
        for form, task in self.sound("review").items():
            if form == "flat":
                continue
            good = self.stored(task, form)
            for changes in [dict(format=float(form)), dict(format=True), dict(format=str(form)), dict(format=1),
                            dict(format=5 - form), dict(task={}), dict(task=None), dict(task=dict(task, gates=[])),
                            dict(task=dict(task, gates="unit")), dict(ticket="T9"), dict(ticket=""),
                            dict(task={k: v for k, v in task.items() if k != "gates"}),
                            dict(stage="review"), dict(stage="done"), dict(task=dict(task, stage="")),
                            dict(task=dict(task, stage=3)), dict(task=dict(task, stage="done"), stage="done")
                            if form == 3 else dict(stage=engineering.LOCKED_COMMANDS)]:
                with self.subTest(form=form, changes=str(changes)[:60]):
                    self.assert_damaged(dict(good, **changes))

    def test_wrong_shaped_fields_are_refused_untouched(self):
        gone = object()  # the field is missing
        for form, task in self.sound("review", check=True).items():
            check = task["checks"][0]
            table = {
                "gates": [[["a"]], [[1]], [["a", "a"]], [[""]], [[" a"]], [[]], "unit", [None]],
                "stage": ["bogus", "accepted", None, 3, gone],
                "ticket": ["", 5, None, gone], "branch": ["", None, 5, gone], "base": ["", None, 5, gone],
                "roles": ["developer", [1], [["x"]], None, gone],
                "sha": [5, None, gone],
                "checks": ["x", None, gone, [1], [{}], [dict(check, suite=5)], [{"suite": "unit"}],
                           [dict(check, exit="0")], [dict(check, exit=True)], [dict(check, started="no")],
                           [dict(check, argv="x")], [dict(check, argv=[])], [dict(check, argv=[1])]],
                "reviews": [[], None, gone, {"tester": 1}, {"tester": ["x"]}], "attempts": ["x", {}],
            }
            if form == 3:
                table["review_records"] = [gone, None, [], {"tester": []}, {"tester": [{}]}]
            else:
                table["review_records"] = [{}]
            for key, values in table.items():
                for value in values:
                    with self.subTest(key=key, value=value, form=form):
                        bad = {k: v for k, v in task.items() if k != key}
                        if value is not gone:
                            bad[key] = value
                        self.assert_damaged(self.stored(bad, form))
        done = {k: v for k, v in task.items() if k != "sha"}  # a done task needs its evidence too
        self.path.write_text(json.dumps(dict(format=2, ticket="T1", stage="done", task=dict(done, stage="done"))))
        self.assertIn("damaged", self.run_new("status").stderr)

    def test_wrong_shaped_commands_are_refused_untouched(self):
        task = self.sound("review", check=True)[3]
        run = self.PASS
        amendment = dict(label="unit", old=["a"], new=run, reason="typo", stage="active", checks=[])
        ok = dict(task, amendments=[amendment])
        self.path.write_text(json.dumps(self.stored(ok, 3)))
        self.assertEqual(self.state()["task"], ok)
        table = {
            "commands": [None, [], "x", {}, {"unit": run}, {"unit": run, "integration": []},
                         {"unit": run, "integration": "x"}, {"unit": run, "integration": [1]},
                         {"unit": run, "integration": run, "other": run}],
            "checks": [[dict(task["checks"][0], argv=["true"])], [dict(suite="unit", exit=0)],
                       [dict(suite="extra", exit=0)]],
            "amendments": [None, {}, ["x"], [{}]] + [[dict(amendment, **change)] for change in [
                dict(label="other"), dict(label=1), dict(old=[]), dict(old="x"), dict(new=None), dict(reason=" "),
                dict(reason=1), dict(stage="done"), dict(checks=None), dict(checks=[{}])]]}
        for key, values in table.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    self.assert_damaged(self.stored(dict(task, **{key: value}), 3), [["status"], ["accept"]])
        for data in [dict(task), self.stored(task, 2), dict(self.stored(dict(task, stage="done"), 2)),
                     self.stored({k: v for k, v in task.items() if k != "commands"}, 3),
                     dict(self.stored(dict(task, stage="done"), 3), stage="done"),
                     {k: v for k, v in ok.items() if k != "commands"}, dict(task, stage="done")]:
            with self.subTest(keys=list(data)):
                self.assert_damaged(data, [["status"], ["accept"], ["start", "T2", "S", "low", "x", "--gate", "a"]])

    def test_malformed_gate_lists_are_refused_untouched(self):
        for form, task in self.sound("review", check=True).items():
            for gates in ([], ["a", "a"], [""], [" a"], ["a "], ["a", ""]):
                with self.subTest(gates=gates, form=form):
                    self.assert_damaged(self.stored(dict(task, gates=gates), form))

    def test_active_task_fields_and_ticket_names_are_validated(self):
        tasks = self.sound("active")
        saved = len(list((self.root / ".git/uaef").glob("abandoned-*")))
        for form, task in tasks.items():
            for key, value in [("checks", [{"suite": 1}]), ("checks", "x"), ("sha", 5), ("reviews", []),
                               ("ticket", "a/b"), ("ticket", "../x"), ("ticket", "T 1")]:
                with self.subTest(key=key, value=value, form=form):
                    self.assert_damaged(self.stored(dict(task, **{key: value}), form), [["status"], ["abandon", "x"]])
        self.assertEqual(len(list((self.root / ".git/uaef").glob("abandoned-*"))), saved)

    def test_real_older_checkpoints_load_at_every_stage(self):
        for name, gates in [("alpha4", []), ("alpha6", ["unit"]), ("alpha10", ["unit"])]:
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
        for value in (3.0, 2.0, True):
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
                for args in [["accept"], ["rework"], ["submit"], ["adopt", "--gate", "z"],
                             ["gate", "--label", "unit", "x"], ["review", "tester", sha, "e"],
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

    # Locked gate commands.
    def test_first_command_is_stored_and_a_change_needs_a_reason(self):
        self.cli("gate", "--label", "unit", "x", ok=False)  # no task
        self.cli("start", "T1", "S", "low", "x", "--gate", "unit", "--gate", "a=b")
        self.assertEqual(self.state()["task"]["commands"], {})
        for args in [["--label", "unit"], ["--label", "unit", "--"], ["--label", "other", "x"], ["--label", "a", "x"]]:
            before = self.path.read_bytes()
            self.cli("gate", *args, ok=False)
            self.assertEqual(self.path.read_bytes(), before)
        self.cli("gate", "--label", "a=b", "--", "tool", "--reason", "part of the command")
        self.cli("gate", "--label", "unit", "tool", "-v")
        self.assertEqual(self.state()["task"]["commands"],
                         {"a=b": ["tool", "--reason", "part of the command"], "unit": ["tool", "-v"]})
        before = self.path.read_bytes()
        self.cli("gate", "--label", "unit", "tool", "-v")  # the same command changes nothing
        self.cli("gate", "--label", "unit", "--reason", "x", "tool", "-v")
        self.cli("gate", "--label", "unit", "tool", ok=False)
        self.cli("gate", "--label", "unit", "--reason", " ", "tool", ok=False)
        self.assertEqual(self.path.read_bytes(), before)
        self.cli("gate", "--label", "unit", "--reason", "typo", "tool")
        task = self.state()["task"]
        self.assertEqual(task["commands"]["unit"], ["tool"])
        self.assertEqual(task["amendments"], [dict(label="unit", old=["tool", "-v"], new=["tool"], reason="typo",
                                                   stage="active", checks=[])])
        self.git("switch", "-qc", "other")
        self.cli("gate", "--label", "unit", "--reason", "x", "z", ok=False)

    def test_submit_needs_every_command(self):
        self.cli("start", "T1", "S", "low", "x", "--gate", "unit", "--gate", "lint", "--gate", "build")
        self.cli("gate", "--label", "lint", "x")
        self.commit("updated")
        result = self.run_new("submit")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unit, build", result.stderr)
        self.assertNotIn("lint", result.stderr)
        self.assertIn("gate --label LABEL PROGRAM ARG...", result.stderr)
        self.assertEqual(self.state()["task"]["stage"], "active")
        for label in ("unit", "build"):
            self.cli("gate", "--label", label, "x")
        self.cli("submit")

    def test_another_command_cannot_pass_a_locked_gate(self):
        self.candidate()
        (self.root / ".git/code").write_text("0")
        ran = self.root / ".git/ran"
        before = self.path.read_bytes()
        for argv in [[sys.executable, "-c", f"open({str(ran)!r}, 'w')"], [*self.CODE, "x"], self.CODE[:-1]]:
            result = self.run_new("check", "--label", "fixture", *argv)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("locked", result.stderr)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(ran.exists())
        self.cli("accept", ok=False)
        self.cli("check", "--label", "extra", ok=False)  # an undeclared check has no stored command
        self.cli("check", "--label", "extra", "--", *self.PASS)
        self.cli("check", "--label", "fixture")
        self.assertEqual([(c["suite"], c["exit"], c["argv"]) for c in self.state()["task"]["checks"]],
                         [("extra", 0, self.PASS), ("fixture", 0, self.CODE)])
        self.cli("accept")

    def test_amendment_after_a_pass_needs_a_new_run(self):
        self.candidate()
        self.check()
        self.cli("check", "--label", "extra", *self.PASS)
        old = self.state()["task"]["checks"]
        self.cli("gate", "--label", "fixture", *self.PASS, ok=False)
        self.assertEqual(self.state()["task"]["checks"], old)
        self.cli("gate", "--label", "fixture", "--reason", "wider\x1b[2J\u202e scope", *self.PASS)
        status = self.state()
        self.assertEqual(status["gates"], {"fixture": "NotRun", "extra": "Passed"})
        amendment = status["task"]["amendments"][0]
        self.assertEqual((amendment["stage"], amendment["checks"], amendment["old"]), ("review", old[:1], self.CODE))
        self.cli("accept", ok=False)
        self.cli("check", "--label", "fixture")
        result = self.run_new("accept")
        self.assertEqual(result.returncode, 0, result.stderr)
        for part in ["fixture", "wider\\x1b[2J\\u202e scope", "'.git/code'", '"pass"']:
            self.assertIn(part, result.stderr)
        self.assertNotIn("\x1b", result.stderr)
        self.assertEqual(self.state()["task"]["amendments"], [amendment])
        self.cli("gate", "--label", "fixture", "--reason", "late", "x", ok=False)

    def test_amendment_never_clears_a_failure(self):
        self.candidate()
        for change in ["failed", "failed, then passed", "interrupted"]:
            with self.subTest(change=change):
                if change == "interrupted":
                    self.check()
                    data = json.loads(self.path.read_text())
                    data["task"]["checks"][0]["exit"] = None  # what a killed check leaves behind
                    self.path.write_text(json.dumps(data))
                else:
                    self.check(4)
                if change == "failed, then passed":
                    self.check()
                before = self.path.read_bytes()
                result = self.run_new("gate", "--label", "fixture", "--reason", "x", *self.PASS)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("rework", result.stderr)
                self.assertEqual(self.path.read_bytes(), before)
                self.cli("rework")
                self.cli("submit")
        self.cli("rework")
        self.cli("gate", "--label", "fixture", "--reason", "x", *self.PASS)
        self.cli("submit")
        self.cli("rework")
        task = self.state()["task"]
        self.assertEqual((len(task["amendments"]), len(task["attempts"]), task["attempts"][0]["checks"][0]["exit"]),
                         (1, 5, 4))

    def test_amendment_after_a_command_that_never_started(self):
        self.candidate(command=["no-such-command-uaef"])
        self.cli("check", "--label", "fixture", ok=False)
        entry = dict(suite="fixture", exit=None, argv=["no-such-command-uaef"], started=False)
        self.assertEqual(self.state()["task"]["checks"], [entry])
        self.cli("gate", "--label", "fixture", "--reason", "typo", *self.PASS)
        task = self.state()["task"]
        self.assertEqual((task["checks"], task["amendments"][0]["checks"]), ([], [entry]))
        self.cli("accept", ok=False)
        self.cli("check", "--label", "fixture")
        self.cli("accept")

    def test_arguments_are_stored_and_passed_unchanged(self):
        args = ["C:\\Program Files\\my tool\\", 'say "hi"', "it's", "a=b", "$HOME", "%PATH%", "*", "", "a\\\"b", "\u0131\u015f", "--"]
        code = "import json, pathlib, sys; pathlib.Path('.git/args').write_text(json.dumps(sys.argv[1:]))"
        command = [sys.executable, "-c", code, *args]
        self.candidate(command=command)
        self.assertEqual(self.state()["task"]["commands"]["fixture"], command)
        self.cli("check", "--label", "fixture")
        self.assertEqual(json.loads((self.root / ".git/args").read_text()), args)
        self.cli("check", "--label", "fixture", *command)
        self.cli("accept")

    REPORT = ("import pathlib, sys; path = sys.argv[1].partition('=')[2]; pathlib.Path('.git/where').write_text(path); "
              "text = pathlib.Path('.git/content').read_text(); text and pathlib.Path(path).write_text(text); "
              "raise SystemExit(int(pathlib.Path('.git/code').read_text()))")

    def test_junit_token_gets_a_fresh_report_that_is_removed(self):
        command = [sys.executable, "-c", self.REPORT, "--junitxml={junit}"]
        good = "<testsuite><testcase/></testsuite>"
        self.candidate(command=command)
        seen = set()
        for content, code, executed in [
                (good, 0, 1), (good, 3, None), ("", 0, None), ("<broken", 0, None),
                ('<?xml version="1.0" encoding="nope"?><testsuite><testcase/></testsuite>', 0, None), ("<testsuite/>", 0, None),
                ("<testsuite><testcase><failure/></testcase></testsuite>", 0, None)]:
            with self.subTest(content=content, code=code):
                (self.root / ".git/content").write_text(content)
                (self.root / ".git/code").write_text(str(code))
                self.cli("check", "--label", "fixture", ok=executed is not None)
                entry = self.state()["task"]["checks"][-1]
                self.assertEqual((entry["argv"], entry.get("executed"), entry["exit"]),
                                 (command, executed, 0 if executed else code or None))
                self.assertIs(entry.get("started", True), True)
                where = Path((self.root / ".git/where").read_text())
                self.assertFalse(where.parent.exists())
                self.assertNotIn(self.root.resolve(), where.resolve().parents)
                seen.add(where)
                self.cli("accept", ok=False) if executed is None else None
                self.cli("rework")
                self.cli("submit")
        self.assertEqual(len(seen), 7)
        (self.root / ".git/content").write_text(good)
        (self.root / ".git/code").write_text("0")
        self.cli("check", "--label", "extra", *command)  # the same for an undeclared check
        self.assertEqual(self.state()["task"]["checks"][-1]["executed"], 1)
        self.assertFalse(Path((self.root / ".git/where").read_text()).parent.exists())
        report = self.root / ".git/report.xml"
        self.cli("check", "--label", "fixture", "--junit", str(report))
        self.assertEqual((self.root / ".git/where").read_text(), str(report))
        self.assertTrue(report.exists())
        self.cli("accept")

    def test_junit_report_is_never_placed_in_the_checkout(self):
        self.candidate(command=[*self.PASS, "{junit}"])
        inside = self.root / ".git" / "tmp"
        inside.mkdir()
        before = self.path.read_bytes()
        result = subprocess.run([sys.executable, BASE / "engineering.py", "check", "--label", "fixture"],
                                env=dict(os.environ, TMPDIR=str(inside), TEMP=str(inside), TMP=str(inside)),
                                cwd=self.root, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("temporary directory", result.stderr)
        self.assertEqual((self.path.read_bytes(), list(inside.iterdir())), (before, []))

    @unittest.skipIf(sys.platform == "win32", "Windows ends the process without a signal")
    def test_junit_report_is_removed_after_an_interruption(self):
        for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=number):
                self.interrupt_report(number)
                self.cli("abandon", "next case")
                self.commit(f"after {number}")

    def interrupt_report(self, number):
        (self.root / ".git/started").unlink(missing_ok=True)
        code = ("import pathlib, sys, time; pathlib.Path(sys.argv[1]).touch(); "
                "pathlib.Path('.git/where').write_text(sys.argv[1]); pathlib.Path('.git/started').touch(); time.sleep(60)")
        self.candidate(command=[sys.executable, "-c", code, "{junit}"])
        process = subprocess.Popen([sys.executable, BASE / "engineering.py", "check", "--label", "fixture"],
                                   cwd=self.root, stderr=subprocess.DEVNULL, preexec_fn=plain_signals)
        deadline = time.time() + 20
        while not (self.root / ".git/started").exists() and time.time() < deadline:
            time.sleep(0.05)
        where = Path((self.root / ".git/where").read_text())
        self.assertTrue(where.exists())
        process.send_signal(number)
        self.assertNotEqual(process.wait(20), 0)
        self.assertFalse(where.parent.exists())
        self.assertFalse((self.root / ".git/uaef/writer.lock").exists())
        entry = self.state()["task"]["checks"][-1]
        self.assertEqual((entry["exit"], "started" in entry), (None, False))
        self.cli("gate", "--label", "fixture", "--reason", "x", *self.PASS, ok=False)  # interrupted: use rework
        self.cli("accept", ok=False)

    @unittest.skipIf(sys.platform == "win32", "Windows ends the process without a signal")
    def test_a_second_signal_does_not_interrupt_the_cleanup(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import engineering; from pathlib import Path\n"
                "engineering.catch_signals()\n"
                "try:\n    Path('started').touch(); time.sleep(60)\n"
                "finally:\n    Path('cleaning').touch(); time.sleep(0.4); Path('cleaned').touch()")
        for pair in [(signal.SIGTERM, signal.SIGHUP), (signal.SIGHUP, signal.SIGTERM), (signal.SIGTERM, signal.SIGTERM),
                     (signal.SIGINT, signal.SIGINT), (signal.SIGINT, signal.SIGTERM), (signal.SIGHUP, signal.SIGINT)]:
            with self.subTest(signals=pair), tempfile.TemporaryDirectory() as directory:
                process = subprocess.Popen([sys.executable, "-I", "-c", code, str(BASE)], cwd=directory,
                                           stderr=subprocess.DEVNULL, preexec_fn=plain_signals)
                for number, name in zip(pair, ("started", "cleaning")):
                    deadline = time.time() + 20
                    while not Path(directory, name).exists() and time.time() < deadline:
                        time.sleep(0.02)
                    process.send_signal(number)
                # Ctrl-C stays a KeyboardInterrupt, which ends Python with that signal.
                self.assertEqual(process.wait(20), -signal.SIGINT if pair[0] == signal.SIGINT else 1)
                self.assertTrue(Path(directory, "cleaned").exists())

    @unittest.skipIf(sys.platform == "win32", "Windows has no SIGHUP")
    def test_an_ignored_signal_stays_ignored(self):
        for number in (signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=number):
                for name in ("started", "go"):
                    (self.root / ".git" / name).unlink(missing_ok=True)
                self.ignored_signal(number)
                self.commit(f"after {number}")

    def ignored_signal(self, number):
        code = ("import pathlib, time; pathlib.Path('.git/started').touch()\n"
                "while not pathlib.Path('.git/go').exists(): time.sleep(0.05)")
        self.candidate(command=[sys.executable, "-c", code])
        process = subprocess.Popen([sys.executable, BASE / "engineering.py", "check", "--label", "fixture"],
                                   cwd=self.root, stdout=subprocess.DEVNULL,
                                   preexec_fn=lambda: signal.signal(number, signal.SIG_IGN))  # as nohup does
        deadline = time.time() + 20
        while not (self.root / ".git/started").exists() and time.time() < deadline:
            time.sleep(0.05)
        process.send_signal(number)
        time.sleep(0.2)
        (self.root / ".git/go").touch()
        self.assertEqual(process.wait(20), 0)
        self.cli("accept")

    def test_junit_error_element_blocks_acceptance(self):
        self.candidate(gate="unit", command=self.JUNIT)
        self.junit("<testsuite><testcase><error/></testcase></testsuite>", False)

    def test_a_check_that_changes_the_checkout_is_not_recorded_as_passed(self):
        self.candidate(command=[sys.executable, "-c", "open('leftover', 'w').close()"])
        self.cli("check", "--label", "fixture", ok=False)
        (self.root / "leftover").unlink()  # a clean checkout again must not turn the run into a pass
        self.assertIsNone(self.state()["task"]["checks"][0]["exit"])
        self.cli("accept", ok=False)

    def test_an_existing_junit_report_is_not_read_again(self):
        self.candidate(gate="unit")
        (self.root / ".git/code").write_text("0")  # the command exits 0 and writes no report
        report = self.root / ".git" / "old.xml"
        report.write_text("<testsuite><testcase/></testsuite>")
        before = self.path.read_bytes()
        result = self.run_new("check", "--label", "unit", "--junit", str(report))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("new report path", result.stderr)
        self.assertEqual(self.path.read_bytes(), before)
        self.cli("accept", ok=False)

    def test_a_command_of_an_undeclared_gate_is_damage_before_submit_too(self):
        self.stage("active")
        task = json.loads(self.path.read_text())["task"]
        task["commands"]["other"] = self.PASS
        self.assert_damaged(self.stored(task, 3), [["status"], ["submit"]])

    def test_tasks_without_commands_keep_their_rules(self):
        for stage in ("active", "review"):
            with self.subTest(stage=stage):
                self.stage(stage, by="alpha10", gates=["unit"])
                result = self.run_new("gate", "--label", "unit", *self.PASS)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("own rules", result.stderr)
                if stage == "active":
                    self.commit("updated")
                    self.cli("submit")
                self.cli("check", "--label", "unit", ok=False)
                literal = [sys.executable, "-c", "import sys; raise SystemExit(sys.argv[1] != '{junit}')", "{junit}"]
                self.cli("check", "--label", "unit", *literal)
                self.assertEqual(self.state()["task"]["checks"], [dict(suite="unit", exit=0, argv=literal)])
                self.assertEqual(json.loads(self.path.read_text())["format"], 2)
                self.assertEqual(json.loads(self.old_cli("alpha10", "status").stdout)["gates"], {"unit": "Passed"})
                self.cli("accept")
                self.assertNotIn("commands", self.state()["task"])

    def test_storage_of_an_unfinished_and_a_finished_task(self):
        self.assertEqual(engineering.LOCKED, "locked: finish with /ua 6.0.0-alpha.7 or newer, or abandon")
        self.stage("review")
        self.assertEqual(json.loads(self.path.read_text())["format"], 3)
        self.cli("abandon", "x")
        saved = json.loads(next((self.root / ".git/uaef").glob("abandoned-T1-*.json")).read_text())
        self.assertEqual((saved["format"], saved["task"]["abandoned"]), (3, "x"))
        self.commit("again")
        self.stage("done")
        data = json.loads(self.path.read_text())
        self.assertEqual((data["format"], data["stage"], data["task"]["stage"]), (2, "done", "done"))
        self.assertEqual(self.state()["policy"], "commands")

    def test_alpha10_fixture_is_the_released_file(self):
        raw = self.OLD["alpha10"].read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "5014541b1a4b058a5ed102b63ba1e1d8459b4e08762a7fdd92c40421f247f0bf")

    # Structured reviews.
    def test_every_missing_unknown_or_wrong_review_field_is_refused(self):
        self.candidate("medium")
        head = self.git("rev-parse", "HEAD")
        finding = dict(severity="low", status="open", text="x")
        command = dict(command="x", exit=0, result="ok")
        blank = ["", " \n", "\u200b\u202e", "\u3164\u2800\u115f\u1160\uffa0 ", "\ufe0f", "\u034f", "\u17b4", "\u0301", 1, None, ["x"]]
        proofs = [None, "x", {}, dict(method="base"), dict(method="other", detail="x"), dict(method="base", detail=" "),
                  dict(method=["base"], detail="x"), dict(method="base", detail="x", more=1)]
        table = {
            "verdict": ["PASS", "", None, True, ["pass"], {}],
            "reviewed_sha": ["", None, 5, head[:12], head.upper() + "0", "HEAD", "main", "--all"],
            "delta": blank, "checked": [None, [], "x", {}] + [[b] for b in blank],
            "files": [None, [], "sample", {}, [1], [None], ["sample", ""]],
            "commands": [None, [], {}, ["x"], [{}], [dict(command, more=1)], [dict(command, exit=True)],
                         [dict(command, exit="0")], [dict(command, exit=0.0)], [dict(command, exit=None)],
                         [dict(command, command=" ")], [dict(command, result="")]],
            "findings": [None, {}, ["x"], [{}]] + [[dict(finding, **change)] for change in [
                dict(severity="major"), dict(severity=["low"]), dict(status="closed"), dict(status=None),
                dict(text=""), dict(text=1), dict(more=1), dict(file=None), dict(file=""),
                dict(file=1), dict(line=1), dict(file="sample", line=0),
                dict(file="sample", line=-1), dict(file="sample", line=True), dict(file="sample", line="1"),
                dict(file="sample", line=None), dict(note=""), dict(note=None), dict(status="tracked"),
                dict(status="waived"), dict(status="waived", note=" "),
                dict(status="tracked", severity="high", note="T2"),
                dict(status="tracked", severity="critical", note="T2")]],
            "test_proof": proofs, "delta_files": [[], ["x"]], "more\x1b[2J": [1]}
        good = self.record()
        engineering.check_review("tester", good)
        for text in ("+", "->", "!", "\u20ac", "7", "\u0131"):
            engineering.check_review("tester", dict(good, checked=[text]))
        for key, values in table.items():
            for value in values:  # in this process: the shape needs no Git, and there are many cases
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    engineering.check_review("tester", dict(good, **{key: value}))
            if key in good:
                with self.subTest(missing=key), self.assertRaisesRegex(ValueError, key):
                    engineering.check_review("tester", {k: v for k, v in good.items() if k != key})
            with self.subTest(command=key):  # one case of each field through the command
                self.assertIn("review-format", self.review(dict(good, **{key: values[-1]}), ok=False))
        for key in ("checked", "files"):
            with self.subTest(entry=key), self.assertRaisesRegex(ValueError, f"^{key} entry 2 must be"):
                engineering.check_review("tester", dict(good, **{key: ["sample", " "]}))
        for change in [dict(reviewed_sha="0" * 40), dict(reviewed_sha="f" * 40), dict(files=["absent"]),
                       dict(findings=[dict(finding, file="absent")]), dict(findings=[dict(finding, file="sample", line=2)])]:
            with self.subTest(change=change):
                self.review(dict(good, **change), ok=False)
        self.review(good)

    def test_test_proof_and_commands_depend_on_the_role(self):
        self.candidate("high")
        self.review(self.record("security", test_proof=dict(method="none", detail="x")), role="security", ok=False)
        self.review(self.record("security", commands=[]), role="security")
        for method in ("base", "mutation", "none"):
            self.review(self.record(test_proof=dict(method=method, detail="x")))

    def test_review_input_is_strict_json_of_bounded_size(self):
        self.candidate("medium")
        text = json.dumps(self.record())
        for raw in [b"", b"{", b"[]", b"null", text.encode("utf-16"), text.encode() + b"x", b"\xff" + text.encode(),
                    text.replace("3 passed", "\u0131").encode("latin1", "ignore").replace(b"criteria", b"\xe9"),
                    text.replace('"verdict"', '"verdict": "fail", "verdict"').encode(),
                    text.replace('"exit"', '"exit": 1, "exit"').encode(), text.replace('"exit": 0', '"exit": NaN').encode(),
                    b"[" * 200_000, text.encode() + b" " * 1_000_000]:
            with self.subTest(raw=raw[:40], size=len(raw)):
                self.review(raw, ok=False)
        head = self.git("rev-parse", "HEAD")
        for source in ["looks good to me", str(self.root / ".git"), str(self.root / ".git/none.json"), "", "x" * 5000]:
            with self.subTest(source=source[:40]):
                result = self.run_new("review", "tester", head, source)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("review-format", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.state()["task"]["reviews"], {})
        self.review(b"\xef\xbb\xbf" + text.encode())  # a BOM, as Windows tools write it
        result = subprocess.run([sys.executable, BASE / "engineering.py", "review", "tester", head, "-"],
                                input=text.encode(), cwd=self.root, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state()["task"]["review_records"]["tester"], [self.record()] * 2)

    def test_review_paths_are_exact_repository_files(self):
        (self.root / "sub").mkdir()
        for name in ["-n", "--output=made", "sub/\u0131.txt"]:
            (self.root / name).write_text("a\nb")
        (self.root / "empty").write_text("")
        (self.root / "gone").write_text("a\nb\nc\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "files")
        self.cli("start", "T1", "M", "medium", "x", "--gate", "fixture")
        self.cli("gate", "--label", "fixture", *self.PASS)
        self.git("rm", "-q", "gone")
        self.commit("one\ntwo")
        self.cli("submit")
        self.cli("check", "--label", "fixture")
        outside = self.root.parent / (self.root.name + "-outside")
        outside.write_text("x")
        self.addCleanup(outside.unlink)
        for name in ["../" + outside.name, str(outside), str(self.root / "sample"), "./sample", "sub/../sample", "sub",
                     "sub/", "sub\\\u0131.txt", ":(glob)*", ":/sample", "*", "--help", "sample\n", "sample\0", "Sample",
                     ".git/config", "HEAD:sample", "\ud800", "x\x1b[2J\u202e"]:
            with self.subTest(name=name):
                self.review(self.record(files=["sample", name]), ok=False)
                self.review(self.record(findings=[dict(severity="low", status="fixed", text="x", file=name)]), ok=False)
        names = ["-n", "--output=made", "sub/\u0131.txt", "empty", "gone", "sample"]
        self.review(self.record(files=names))
        self.assertFalse((self.root / "made").exists())
        for name, line, ok in [("sample", 2, True), ("sample", 3, False), ("-n", 2, True), ("--output=made", 3, False),
                               ("empty", 1, False), ("gone", 3, True), ("gone", 4, False)]:
            with self.subTest(name=name, line=line):
                self.review(self.record(findings=[dict(severity="low", status="fixed", text="x", file=name, line=line)]), ok=ok)
        self.review(self.record(findings=[dict(severity="low", status="fixed", text="whole repository")]))
        self.cli("accept")

    def test_verdict_and_open_findings_block_accept(self):
        self.candidate("medium")
        self.check()
        hostile = "leak\x1b[2J\u202e\nDone"
        finding = dict(severity="high", status="open", text=hostile, file="sample", line=1)
        cases = [(dict(verdict="fail"), "verdict fail")] + [
            (dict(findings=[dict(finding, severity=level)]), f"open {level} sample:1: leak\\x1b[2J\\u202e\\nDone")
            for level in ("critical", "high", "medium", "low")]
        for changes, message in cases:
            with self.subTest(changes=changes):
                self.review(self.record(**changes))
                result = self.run_new("accept")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("tester: " + message, result.stderr)
                self.assertNotIn("\x1b", result.stderr)
                self.assertEqual(self.state()["task"]["stage"], "review")
        self.review(self.record(findings=[
            dict(finding, severity="info"), dict(finding, status="fixed"), dict(finding, status="waived", note="owner said\x07 ok"),
            dict(finding, severity="medium", status="tracked", note="T2")]))
        self.assertEqual(len(self.state()["task"]["review_records"]["tester"]), 6)  # every record is kept
        result = self.run_new("accept")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Marked waived in the tester record, owner decision not verified by this tool: high sample:1: leak",
                      result.stderr)
        self.assertNotIn("Waived by the owner", result.stderr)
        self.assertIn("owner said\\x07 ok", result.stderr)
        self.assertIn("Marked tracked in the tester record, tracking item not verified by this tool: medium sample:1: leak",
                      result.stderr)
        # One line for the waived and the tracked finding and one for each of the five replaced records.
        lines = result.stderr.strip().split("\n")
        self.assertEqual(sum(line.startswith("Replaced tester record on the same content: ") for line in lines), 5)
        self.assertEqual(len(lines), 7)
        for part in ["verdict fail", "open critical sample:1: leak", "open low sample:1: leak"]:
            self.assertIn("Replaced tester record on the same content: " + part, result.stderr)
        data = json.loads(self.path.read_text())
        self.assertEqual((data["format"], data["task"]["reviews"]), (2, {"tester": "pass"}))
        self.assertEqual(json.loads(self.old_cli("alpha10", "status").stdout)["task"]["reviews"], {"tester": "pass"})

    def test_accept_names_failures_of_an_earlier_attempt_on_the_same_commit(self):
        self.candidate("medium")
        self.check(4)
        self.review(self.record(verdict="fail"))
        self.cli("rework")
        self.cli("submit")
        self.check()
        data = json.loads(self.path.read_text())
        data["task"]["checks"][0]["exit"] = None  # interrupted
        self.path.write_text(json.dumps(data))
        self.cli("rework")
        self.cli("submit")
        self.cli("check", "--label", "extra", "no-such-command-uaef", ok=False)  # never started: no failure
        self.cli("rework")
        self.cli("submit")
        self.check()
        self.review(self.record(findings=[dict(severity="info", status="open", text="note")]))
        self.review(self.record())
        result = self.run_new("accept")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(result.stderr.strip().split("\n")), [
            "Earlier attempt on the same content: check fixture did not pass",
            "Earlier attempt on the same content: check fixture failed with exit 4",
            "Replaced tester record on the same content: verdict fail"])

    def test_a_lost_commit_does_not_hide_an_earlier_failure(self):
        self.candidate("medium")
        tree = self.git("rev-parse", "HEAD^{tree}")
        self.check(4)
        self.cli("rework")
        self.git("commit", "-q", "--amend", "-m", "amended")
        self.cli("submit")
        self.check()
        self.review(self.record())
        data = json.loads(self.path.read_text())
        self.assertEqual(data["task"]["attempts"][0]["tree"], tree)
        data["task"]["attempts"][0]["sha"] = "0" * 40  # as after git gc
        for bad in ("", "x", tree[:12], tree.upper() + "0", 1, None, [tree]):
            with self.subTest(tree=bad):
                task = dict(data["task"], attempts=[dict(data["task"]["attempts"][0], tree=bad)])
                self.assert_damaged(self.stored(task, 3), [["status"], ["accept"]])
        self.path.write_text(json.dumps(data))
        result = self.run_new("accept")
        self.assertEqual((result.returncode, result.stderr),
                         (0, "Earlier attempt on the same content: check fixture failed with exit 4\n"))
        self.assertEqual(self.old_cli("alpha10", "status").returncode, 0)  # a finished task stays readable there
        self.start_old("alpha10", "T2", ["g"])

    def test_an_empty_commit_does_not_hide_an_earlier_failure(self):
        self.candidate("medium")
        self.check(4)
        waived = dict(severity="high", status="waived", text="hole", note="owner")
        self.review(self.record(verdict="fail", findings=[waived]))
        self.cli("rework")
        self.git("commit", "-q", "--allow-empty", "-m", "same content")
        self.cli("submit")
        self.check()
        self.review(self.record())
        data = json.loads(self.path.read_text())
        data["task"]["attempts"][0].pop("tree")  # without it the commit is read
        lost = dict(data["task"]["attempts"][0], sha="0" * 40)  # its commit no longer exists
        data["task"]["attempts"] += [lost, {key: value for key, value in lost.items() if key != "sha"}]
        self.path.write_text(json.dumps(data))
        result = self.run_new("accept")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.strip().split("\n"), [
            "Earlier attempt on the same content: check fixture failed with exit 4",
            "Replaced tester record on the same content: verdict fail; marked waived: high hole"])

    def test_accept_is_quiet_about_an_attempt_on_another_commit(self):
        self.candidate("medium")
        self.check(4)
        self.review(self.record(verdict="fail"))
        self.cli("rework")
        self.commit("fixed")
        self.cli("submit")
        self.check()
        self.review(self.record())
        result = self.run_new("accept")
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_a_later_fail_replaces_a_pass_and_rework_keeps_the_records(self):
        self.candidate("medium")
        self.check()
        self.review(self.record())
        self.review(self.record(verdict="fail"))
        self.assertEqual(self.state()["task"]["reviews"], {"tester": "fail"})
        self.cli("accept", ok=False)
        self.cli("rework")
        task = self.state()["task"]
        self.assertNotIn("review_records", task)
        self.assertEqual([r["verdict"] for r in task["attempts"][0]["review_records"]["tester"]], ["pass", "fail"])
        self.cli("submit")
        self.check()
        self.assertIn("tester: missing", self.run_new("accept").stderr)

    def test_review_of_another_commit_needs_and_shows_the_delta(self):
        base = self.git("rev-parse", "HEAD")
        self.commit("task base")
        self.cli("start", "T1", "M", "medium", "x", "--gate", "fixture")
        self.cli("gate", "--label", "fixture", *self.PASS)
        self.commit("examined")
        examined = self.git("rev-parse", "HEAD")
        (self.root / "\u0131.txt").write_text("new")
        self.git("mv", "sample", "moved")
        self.git("add", "-A")
        self.git("commit", "-qm", "integrated")
        self.cli("submit")
        self.cli("check", "--label", "fixture")
        files = dict(files=["moved"])
        self.git("tag", "-a", "-m", "x", "tagged", examined)
        for sha in [base, self.git("rev-parse", "HEAD~2"), self.git("rev-parse", "tagged"), examined[:20],
                    self.git("rev-parse", "HEAD^{tree}")]:
            with self.subTest(sha=sha):
                self.review(self.record(reviewed_sha=sha, delta="read it", **files), ok=False)
        self.assertIn("reviewed_sha is the task base or a commit before it",
                      self.review(self.record(reviewed_sha=base, delta="x", **files), ok=False))
        self.assertIn("delta", self.review(self.record(reviewed_sha=examined, **files), ok=False))
        shown = self.review(self.record(reviewed_sha=examined, delta="read, ran\u202e nothing", **files))
        delta = ["moved", "sample", "\u0131.txt"]
        for name in ("moved", "sample", ".txt"):
            self.assertIn(name, shown)
        self.assertEqual(sorted(self.state()["task"]["review_records"]["tester"][-1]["delta_files"]), delta)
        result = self.run_new("accept")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("descend", shown + result.stderr)
        for part in ["Delta review (tester)", examined, "sample", "read, ran\\u202e nothing"]:
            self.assertIn(part, result.stderr)

    def test_review_may_name_files_that_only_the_examined_commit_has(self):
        (self.root / "gone").write_text("a\nb\nc")
        self.git("add", "gone")
        self.commit("one\ntwo\nthree")
        self.cli("start", "T1", "M", "medium", "x", "--gate", "fixture")
        self.cli("gate", "--label", "fixture", *self.PASS)
        self.git("rm", "-q", "gone")
        self.commit("one")
        candidate = self.git("rev-parse", "HEAD")
        self.git("switch", "-qc", "tests")
        (self.root / "added").write_text("a\nb")
        (self.root / "gone").write_text("a")
        self.git("add", "added", "gone")
        self.commit("one\ntwo")
        examined = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        self.assertEqual(self.git("rev-parse", "HEAD"), candidate)
        self.cli("submit")

        def record(name, line, sha=examined):
            finding = dict(severity="low", status="fixed", text="x", file=name, line=line)
            return self.record(reviewed_sha=sha, delta="only the added test", files=["added"] if sha == examined else ["sample"],
                               findings=[finding])
        self.review(record("added", 2))
        self.review(record("added", 3), ok=False)
        self.review(record("sample", 1))
        self.review(record("sample", 2), ok=False)  # the candidate counts first
        self.review(record("added", 1, candidate), ok=False)
        self.review(record("gone", 1))
        self.review(record("gone", 2), ok=False)  # the examined commit counts before the task base
        self.review(record("gone", 3, candidate))

    def test_review_of_an_unrelated_commit_is_named(self):
        self.commit("task base")
        self.git("branch", "side", "HEAD~1")
        self.candidate("medium")
        self.check()
        self.git("switch", "-q", "side")
        self.git("commit", "-q", "--allow-empty", "-m", "side")
        side = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        note = f"The tester record examined {side}, which does not descend from the task base"
        self.assertIn(note, self.review(self.record(reviewed_sha=side, delta="nothing")))
        good = self.path.read_bytes()
        data = json.loads(good)
        data["task"]["review_records"]["tester"][0]["reviewed_sha"] = "0" * 40  # no longer in the repository
        self.path.write_text(json.dumps(data))
        stderr = self.run_new("accept").stderr
        self.assertIn(f"The tester record examined {'0' * 40}. Git cannot check now whether it descends from the task base",
                      stderr)
        self.assertNotIn("does not descend", stderr)
        self.path.write_bytes(good)
        self.assertIn(note, self.run_new("accept").stderr)

    def test_line_counts_are_read_once_per_file(self):
        self.candidate("medium")
        findings = [dict(severity="low", status="fixed", text="x", file="sample", line=1)] * 40
        source = self.root / ".git/review.json"
        source.write_text(json.dumps(self.record(findings=findings)))
        task, cwd, real = self.state()["task"], Path.cwd(), subprocess.check_output
        os.chdir(self.root)
        self.addCleanup(os.chdir, cwd)
        with patch.object(engineering.subprocess, "check_output", side_effect=real) as calls:
            engineering.read_review("tester", str(source), task)
        os.chdir(cwd)
        self.assertEqual(sum(call.args[0][1] == "cat-file" for call in calls.call_args_list), 1)

    def test_same_content_in_another_commit_needs_no_delta_text(self):
        self.candidate("medium")
        examined = self.git("rev-parse", "HEAD")
        self.cli("rework")
        self.git("commit", "-q", "--allow-empty", "-m", "same content")
        self.cli("submit")
        self.review(self.record(reviewed_sha=examined))
        self.assertEqual(self.state()["task"]["review_records"]["tester"][0]["delta_files"], [])

    def test_older_tasks_keep_plain_text_reviews(self):
        self.assertEqual(self.old_cli("alpha10", "start", "T1", "M", "medium", "x", "--gate", "fixture").returncode, 0)
        self.commit("updated")
        self.cli("submit")
        self.check()
        head = self.git("rev-parse", "HEAD")
        self.cli("review", "tester", head, " ", ok=False)
        self.cli("review", "tester", head, "-")
        self.cli("review", "tester", head, "looked at it")
        task = self.state()["task"]
        self.assertEqual(task["reviews"], {"tester": "looked at it"})
        self.assertNotIn("review_records", task)
        self.cli("accept")

    def test_damaged_review_records_are_refused_untouched(self):
        self.candidate("medium")
        self.review(self.record())
        self.cli("rework")
        self.cli("submit")
        self.review(self.record())
        task = self.state()["task"]
        good, old = task["review_records"]["tester"][0], task["attempts"][0]
        for change in [dict(reviews={}), dict(reviews={"tester": "fail"}), dict(review_records={}),
                       dict(review_records={"tester": [dict(good, verdict="fail")]}),
                       dict(review_records={"tester": [dict(good, delta_files="x")]}),
                       dict(review_records={"tester": [dict(good, delta_files=[1])]}),
                       dict(review_records={"tester": [{k: v for k, v in good.items() if k != "test_proof"}]}),
                       dict(review_records={"other": [good]}, reviews={"other": "pass"}), dict(attempts=["x"]),
                       dict(attempts=[dict(old, checks=[{}])]),
                       dict(attempts=[dict(old, review_records=[])]), dict(attempts=[dict(old, review_records={"tester": [1]})])]:
            with self.subTest(change=str(change)[:80]):
                self.assert_damaged(self.stored(dict(task, **change), 3), [["status"], ["accept"]])

    def test_review_format_prints_a_valid_example_without_git_or_state(self):
        with tempfile.TemporaryDirectory() as empty:
            result = subprocess.run([sys.executable, BASE / "engineering.py", "review-format"], cwd=empty,
                                    capture_output=True, env=dict(os.environ, PATH=""))
            self.assertEqual((result.returncode, os.listdir(empty)), (0, []))
        text = result.stdout.replace(b"\r\n", b"\n").decode("ascii")
        self.assertLessEqual(max(map(len, text.split("\n"))), 100)
        self.cli("review-format")
        self.assertFalse((self.root / ".git/uaef").exists())
        example = json.loads(text[text.index("\n{"):])
        self.assertTrue(example["findings"])
        self.candidate("medium")
        example.update(reviewed_sha=self.git("rev-parse", "HEAD"), files=["sample"])
        for finding in example["findings"]:
            finding.update(file="sample", line=1)
        self.review(example)
        for word in ["verdict", "reviewed_sha", "delta", "checked", "files", "commands", "findings", "test_proof",
                     *engineering.SEVERITIES, *engineering.STATUSES, "mutation", "none", "note", "line"]:
            self.assertIn(word, text)

    # History and rework reasons.
    def done_files(self, ticket="T1"):
        return sorted((self.root / ".git/uaef").glob(f"done-{ticket}-*.json"))

    def test_start_keeps_the_finished_task(self):
        for by in ("new", "alpha10", "alpha4"):
            with self.subTest(by=by):
                if by == "alpha4":
                    self.legacy_candidate()
                    self.cli("check", "--label", "unit", *self.PASS)
                    self.cli("accept")
                else:
                    self.stage("done", by=by)
                before, known = self.path.read_bytes(), self.done_files()
                for args in [["a..b", "S", "low", "x", "--gate", "a"], ["T2", "S", "low", " ", "--gate", "a"],
                             ["T2", "S", "low", "x"], ["T2", "S", "low", "x", "--gate", " "]]:
                    self.cli("start", *args, ok=False)  # a refused start moves nothing
                self.assertEqual((self.path.read_bytes(), self.done_files()), (before, known))
                self.cli("start", "T2", "S", "low", "x", "--gate", "a")
                saved = [p for p in self.done_files() if p not in known]
                self.assertEqual([p.read_bytes() for p in saved], [before])
                self.assertEqual(self.state()["task"]["ticket"], "T2")
                self.cli("abandon", "next case")
                self.assertEqual(self.done_files("T2"), [])
                self.commit("after " + by)

    def test_long_tickets_never_block_the_next_task(self):
        ticket = "T" * 240
        for step in ("finish", "abandon", "interrupted abandon"):
            with self.subTest(step=step):
                self.cli("start", ticket, "S", "low", "x", "--gate", "fixture")
                self.cli("gate", "--label", "fixture", *self.CODE)
                self.commit(step)
                self.cli("submit")
                self.assertEqual(self.state()["task"]["ticket"], ticket)
                if step == "finish":
                    self.check()
                    self.cli("accept")
                    self.cli("start", "T2", "S", "low", "x", "--gate", "a")
                    self.cli("abandon", "next case")
                    saved = self.done_files("T" * 100)
                else:
                    if step == "interrupted abandon":  # as alpha.10 leaves it when the move fails
                        data = json.loads(self.path.read_text())
                        data["task"]["abandoned"] = "first reason"
                        self.path.write_text(json.dumps(data))
                    self.cli("abandon", "x")
                    saved = sorted((self.root / ".git/uaef").glob("abandoned-TTT*.json"),
                                   key=lambda p: int(p.stem.rsplit("-", 1)[1]))[-1:]
                self.assertEqual(len(saved), 1)
                self.assertLess(len(saved[0].name), 143)  # the shortest limit of a common file system
                task = json.loads(saved[0].read_text())["task"]
                self.assertEqual((task["ticket"], task.get("abandoned")),
                                 (ticket, {"finish": None, "abandon": "x"}.get(step, "first reason")))
                self.assertFalse(self.path.exists())

    def test_interrupted_start_loses_nothing(self):
        self.stage("done")
        before = self.path.read_bytes()
        cwd = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, cwd)
        argv = ["engineering.py", "start", "T2", "S", "low", "x", "--gate", "a"]
        with patch.object(sys, "argv", argv), patch.object(engineering, "save", side_effect=KeyboardInterrupt), \
                patch.object(engineering.signal, "signal"), self.assertRaises(KeyboardInterrupt):
            engineering.main()
        os.chdir(cwd)
        self.assertEqual([p.read_bytes() for p in self.done_files()], [before])
        self.assertEqual(self.state()["task"], {})
        self.cli("start", "T2", "S", "low", "x", "--gate", "a")
        self.assertEqual(len(self.done_files()), 1)

    def test_rework_reason(self):
        for by in ("new", "alpha10"):
            with self.subTest(by=by):
                self.stage("review", by=by)
                before = self.path.read_bytes()
                for blank in ("", " ", "\u200b", "\u3164\u2800"):
                    self.cli("rework", blank, ok=False)
                self.assertEqual(self.path.read_bytes(), before)
                self.cli("rework", "tester found a missing case")
                self.cli("submit")
                self.cli("rework")
                attempts = self.state()["task"]["attempts"]
                self.assertEqual([a.get("reason") for a in attempts], ["tester found a missing case", None])
                self.assertNotIn("reason", attempts[1])
                task = self.state()["task"]
                for reason in ("", " ", 1, None):
                    bad = dict(task, attempts=[dict(attempts[0], reason=reason)])
                    self.assert_damaged(self.stored(bad, 3 if by == "new" else 2), [["status"], ["submit"]])
                self.path.write_text(json.dumps(self.stored(task, 3 if by == "new" else 2)))
                self.cli("abandon", "next case")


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


class EvidenceRules(unittest.TestCase):
    SKILLS = ("skills/ua/SKILL.md", "templates/engineering/SKILL.md")
    PROFILES = tuple(f"templates/agents/uaef-{role}.md" for role in ("tester", "reviewer", "security"))

    def assert_rules(self, names, rules):
        for name in names:
            text = " ".join((BASE / name).read_text().split())
            for rule in rules:
                with self.subTest(name=name, rule=rule):
                    self.assertIn(rule, text)

    def test_gate_commands(self):
        self.assert_rules(self.SKILLS, [
            "the command of every gate with gate --label LABEL PROGRAM ARG..., from the project's real commands "
            "the owner confirmed.",
            "may wait until submit when its scope depends on the change.",
            "Changing one that is set needs --reason TEXT and the owner's approval first.",
            "Put no secrets in commands.", "check --label LABEL for each gate."])

    def test_reviews(self):
        self.assert_rules(self.SKILLS, [
            "Give the full review-format command line", "Record their JSON unchanged with review ROLE SHA FILE",
            "never turn a fail into a pass or a finding into fixed or waived yourself",
            "waived needs the owner's decision, fixed a re-check by that role.",
            "Never ask a reviewer to claim a commit they did not examine.",
            "A report that already contains waived is no approval: ask the owner about that finding before "
            "recording it. If the owner did not decide it, send the report back to that role to set it to open.",
            "For tracked, check that the tracking item exists.",
            # The CLI cannot read a verdict there: any text satisfies accept, as before.
            "On a task with policy gates or legacy, review takes a plain text summary and any text counts as a "
            "pass: record only a genuine pass there, and use rework for a fail."])
        self.assert_rules(self.PROFILES, [
            "If the engineering.py review-format command is supplied, run it and end the report with that JSON.",
            "reviewed_sha is the commit you really had checked out",
            "commands lists only what you really ran, with real exit codes.",
            "Use waived only when the task text you were given quotes the owner's decision, otherwise open."])
        self.assertIn("only when your task text quotes the owner's decision", " ".join(engineering.REVIEW_FORMAT.split()))

    def test_rework_gives_a_reason(self):
        self.assert_rules(self.SKILLS, ['rework "REASON"'])

    def test_new_commands_are_not_ua_commands(self):
        text = (BASE / self.SKILLS[0]).read_text()
        hint = next(line for line in text.split("\n") if line.startswith("argument-hint:"))
        flat = " ".join(text.split())
        listed = flat[flat.index("only when they are the whole request:"):flat.index("help.")]
        for word in ("gate", "review-format"):
            self.assertNotIn(word, re.findall(r"[a-z-]+", hint + listed))


class Licence(unittest.TestCase):
    def test_mit_text_and_notice_in_the_scripts_that_are_copied_alone(self):
        text = (BASE / "LICENSE").read_text()
        copyright = "Copyright (c) 2026 Osman Koc"
        self.assertTrue(text.startswith("MIT License\n\nCopyright (c) 2026 Osman Koc\n"))
        self.assertIn("without restriction", text)
        self.assertIn("[MIT](LICENSE)", (BASE / "README.md").read_text())
        for name in ("engineering.py", "update.py", "install.py"):
            with self.subTest(name=name):
                source = (BASE / name).read_text()
                self.assertEqual(source.split("\n")[1:3], ["# SPDX-License-Identifier: MIT", "# " + copyright])
                self.assertTrue(ast.get_docstring(ast.parse(source)))
