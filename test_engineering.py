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
