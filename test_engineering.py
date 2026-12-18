import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from engineering import BASE, route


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

    def cli(self, *args, ok=True):
        p = subprocess.run([sys.executable, BASE / "engineering.py", *args],
                           cwd=self.root, text=True, capture_output=True)
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def candidate(self, risk="low"):
        self.cli("start", "T1", "S", risk, "sample must change")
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

    def test_guard(self):
        for tool, expected in [("Read", 0), ("Bash", 2), ("Edit", 2), ("Other", 2)]:
            event = dict(hook_event_name="PreToolUse", agent_id="worker", tool_name=tool)
            p = subprocess.run([sys.executable, BASE / "guard.py"], input=json.dumps(event),
                               text=True, capture_output=True)
            self.assertEqual(p.returncode, expected)

    def test_routes(self):
        self.assertEqual(route("S", "low"), ["direct"])
        self.assertIn("reviewer", route("M", "low"))
        self.assertIn("tester", route("L", "low"))
        self.assertIn("security", route("S", "high"))

    def test_duplicate(self):
        self.candidate()
        self.cli("start", "T2", "M", "low", "other", ok=False)

    def junit(self, content, ok):
        report = self.root / ".git" / "report.xml"
        self.cli("check", "--label", "unit", "--junit", str(report), sys.executable,
                 "-c", f"from pathlib import Path; Path({str(report)!r}).write_text({content!r})", ok=ok)
        self.cli("accept", ok=ok)

    def test_zero(self):
        self.candidate()
        self.junit("<testsuite/>", False)

    def test_skipped(self):
        self.candidate()
        self.junit("<testsuite><testcase><skipped/></testcase></testsuite>", False)

    def test_count(self):
        self.candidate()
        self.junit("<testsuite><testcase/></testsuite>", True)

    def test_hidden_error(self):
        self.candidate()
        self.junit("<testsuite><testcase><failure/></testcase></testsuite>", False)


class PersonalSkill(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / "Claude Config"
        self.skill = self.config / "skills/uae"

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
        self.assertIn("name: uae", (self.skill / "SKILL.md").read_text())
        self.assertEqual(len(list((self.config / "agents").glob("*.md"))), 4)
        (self.config / "CLAUDE.md").write_text("owner")
        self.installer("--uninstall")
        self.assertFalse((self.skill / "SKILL.md").exists())
        self.assertEqual((self.config / "CLAUDE.md").read_text(), "owner")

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
            subprocess.check_output(cli + ["start", name, "S", "low", "sample"], cwd=repo)
            self.assertFalse((repo / ".claude").exists())
        for name in ["first", "second"]:
            status = json.loads(subprocess.check_output(cli + ["status"], cwd=self.root / name))
            self.assertEqual(status["task"]["ticket"], name)
