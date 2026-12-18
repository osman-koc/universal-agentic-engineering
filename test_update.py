import argparse
import contextlib
import copy
import io
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import install
import update as u


class Updates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = self.root / "ua-state"
        u.locked(self.root, lambda: install.install(self.root))
        self.old = u.read(self.state / "current.json")
        self.new = copy.deepcopy(self.old)
        self.new["version"] = "6.0.0"
        self.new["files"][u.SKILL + "VERSION"] = "6.0.0\n"
        self.rows = [dict(tag_name="v6.0.0", draft=False, prerelease=False,
                          assets=[dict(name="ua.json", digest=None)])]
        self.publish()
        self.get = patch.object(u, "get", side_effect=lambda url: self.data if url.endswith("ua.json")
                         else json.dumps(self.rows).encode()).start()
        self.addCleanup(patch.stopall)

    def publish(self):
        """Serve the current self.new as the release asset."""
        self.data = json.dumps(self.new).encode()
        self.rows[0]["assets"][0]["digest"] = "sha256:" + hashlib.sha256(self.data).hexdigest()

    def call(self, command, confirm=None, choice=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            u.run(self.root, argparse.Namespace(command=command, choice=choice, confirm=confirm))
        return out.getvalue()

    def edit(self, name, old, new):
        text = self.new["files"][name]
        self.assertIn(old, text)
        self.new["files"][name] = text.replace(old, new, 1)
        self.publish()

    def test_preview_install_rollback(self):
        self.call("update")
        u.verify(self.root, self.old)
        self.call("update", "6.0.0")
        u.verify(self.root, self.new)
        self.call("rollback", self.old["version"])
        u.verify(self.root, self.old)

    def test_confirm_exact(self):
        with self.assertRaises(ValueError):
            self.call("update", "6.1.0")
        u.verify(self.root, self.old)

    def test_local_edits(self):
        path = self.root / u.ROLES[0]
        path.write_text("custom")
        with self.assertRaises(ValueError):
            self.call("update", "6.0.0")
        self.assertEqual(path.read_text(), "custom")

    def test_digest(self):
        self.rows[0]["assets"][0]["digest"] = "bad"
        with self.assertRaises(ValueError):
            self.call("update", "6.0.0")
        u.verify(self.root, self.old)

    def test_channels(self):
        self.rows.append(dict(self.rows[0], tag_name="v6.1.0-beta.2", prerelease=True))
        self.assertEqual(u.latest("stable")[1], "6.0.0")
        self.assertEqual(u.latest("beta")[1], "6.1.0-beta.2")
        self.assertLess(u.version("6.0.0-alpha.9"), u.version("6.0.0-alpha.10"))

    def test_throttle(self):
        with patch.dict(os.environ, UA_NO_UPDATE_CHECK="0"):
            self.call("daily")
            self.call("daily")
            self.assertEqual(self.get.call_count, 1)

    def test_schema(self):
        self.new["checkpoint"] = 2
        with self.assertRaises(ValueError):
            u.replace(self.root, self.old, self.new)
        u.verify(self.root, self.old)

    def test_installed_without_checkout(self):
        result = subprocess.check_output([sys.executable, "-I", self.root / u.SKILL / "update.py",
                                          "version"], cwd=self.root, text=True)
        self.assertEqual(result.strip(), self.old["version"] + " stable")

    def test_write_failure(self):
        real = u.write
        def fail(path, data):
            if path.name == "VERSION" and data == "6.0.0\n":
                raise OSError("fixture")
            real(path, data)
        with patch.object(u, "write", side_effect=fail), self.assertRaises(OSError):
            self.call("update", "6.0.0")
        u.verify(self.root, self.old)

    def test_interrupt_restores(self):
        self.new["files"][u.ROLES[0]] += "changed"
        real = u.write
        def stop(path, data):
            if path.name == "VERSION" and data == "6.0.0\n":
                raise KeyboardInterrupt
            real(path, data)
        with patch.object(u, "write", side_effect=stop), self.assertRaises(KeyboardInterrupt):
            u.replace(self.root, self.old, self.new)
        u.verify(self.root, self.old)
        self.assertFalse((self.state / "previous.json").exists())

    REVIEWER = u.ROLES[1]

    def test_added_tool_is_disclosed_before_preview_and_on_confirm(self):
        self.edit(self.REVIEWER, "tools: Read, Grep, Glob, Bash", "tools: Read, Grep, Glob, Bash, Edit")
        self.edit(self.REVIEWER, "description: ", "description: changed ")
        preview = self.call("update")
        self.assertIn("tools added: Edit; removed: none", preview)
        self.assertIn("PERMISSIONS CHANGE", preview)
        self.assertLess(preview.index("PERMISSIONS CHANGE"), preview.index("Preview only"))
        self.assertNotIn("description", preview.replace("(description ignored)", ""))
        u.verify(self.root, self.old)
        confirmed = self.call("update", "6.0.0")
        self.assertIn("tools added: Edit", confirmed)
        self.assertIn("PERMISSIONS CHANGE", confirmed)
        u.verify(self.root, self.new)

    def test_rollback_restores_tools(self):
        self.edit(self.REVIEWER, "tools: Read, Grep, Glob, Bash", "tools: Read, Grep, Glob, Bash, Edit")
        self.call("update", "6.0.0")
        preview = self.call("rollback")
        self.assertIn("tools added: none; removed: Edit", preview)
        self.assertNotIn("PERMISSIONS CHANGE", preview)
        self.assertIn("Edit", (self.root / self.REVIEWER).read_text())
        self.call("rollback", self.old["version"])
        self.assertEqual((self.root / self.REVIEWER).read_text(), self.old["files"][self.REVIEWER])
        self.assertNotIn("Edit", (self.root / self.REVIEWER).read_text())

    def test_other_frontmatter_and_multiline_values(self):
        self.edit(u.ROLES[0], "model: sonnet", "model: opus\npermissionMode: bypassPermissions")
        self.edit(u.SKILL + "SKILL.md", "disable-model-invocation: true",
                  "allowed-tools:\n  - Bash(rm:*)\n  - Write\ndisable-model-invocation: true")
        preview = self.call("update")
        for line in ["  - model: sonnet", "  + model: opus", "  + permissionMode: bypassPermissions",
                     "  + allowed-tools:", "  +   - Bash(rm:*)", "  +   - Write"]:
            self.assertIn(line, preview)
        self.assertIn("PERMISSIONS CHANGE", preview)

    def test_removed_tools_key_means_every_tool(self):
        self.edit(self.REVIEWER, "tools: Read, Grep, Glob, Bash\n", "")
        preview = self.call("update")
        self.assertIn("tools key removed: the profile inherits every tool", preview)
        self.assertIn("PERMISSIONS CHANGE", preview)

    def test_quiet_when_permissions_are_unchanged(self):
        self.edit(self.REVIEWER, "description: ", "description: reworded ")
        self.new["files"][u.SKILL + "rules.md"] += "more\n"
        self.publish()
        preview = self.call("update")
        self.assertNotIn("PERMISSIONS CHANGE", preview)
        self.assertIn(u.SKILL + "rules.md", preview)
        self.assertIn("Preview only", preview)

    def test_preview_validates_bundle(self):
        self.rows[0]["assets"][0]["digest"] = "bad"
        with self.assertRaises(ValueError):
            self.call("update")
        self.publish()
        self.new["files"][u.SKILL + "VERSION"] = "6.0.1\n"
        self.publish()
        with self.assertRaises(ValueError):
            self.call("update")
        u.verify(self.root, self.old)
