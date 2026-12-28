import argparse
import contextlib
import copy
import io
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import install
import update as u


def plain_signals():
    """In a new test process: no signal is ignored, whatever started the tests (nohup, a shell job)."""
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        signal.signal(getattr(signal, name), signal.SIG_DFL)


class Updates(unittest.TestCase):
    def setUp(self):
        for name in ("SIGTERM", "SIGINT", "SIGHUP"):  # a restore leaves them ignored in this process
            if hasattr(signal, name):
                self.addCleanup(signal.signal, getattr(signal, name), signal.getsignal(getattr(signal, name)))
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
        try:
            with contextlib.redirect_stdout(out):
                u.run(self.root, argparse.Namespace(command=command, choice=choice, confirm=confirm))
        finally:
            self.printed = out.getvalue()
        return self.printed

    def token(self, command):
        """The exact --confirm value the preview prints."""
        lines = [x for x in self.call(command).splitlines() if x.startswith("Confirm with exactly: --confirm ")]
        self.assertEqual(len(lines), 1)
        return lines[0].split("--confirm ")[1]

    def edit(self, name, old, new):
        text = self.new["files"][name]
        self.assertIn(old, text)
        self.new["files"][name] = text.replace(old, new, 1)
        self.publish()

    def test_preview_install_rollback(self):
        self.call("update")
        u.verify(self.root, self.old)
        self.call("update", self.token("update"))
        u.verify(self.root, self.new)
        self.call("rollback", self.token("rollback"))
        u.verify(self.root, self.old)

    def test_confirm_exact(self):
        with self.assertRaises(ValueError):
            self.call("update", "6.1.0")
        u.verify(self.root, self.old)

    def test_local_edits(self):
        path = self.root / u.ROLES[0]
        path.write_text("custom")
        with self.assertRaises(ValueError):
            self.call("update", self.token("update"))
        self.assertEqual(path.read_text(), "custom")

    def test_digest(self):
        self.rows[0]["assets"][0]["digest"] = "bad"
        with self.assertRaises(ValueError):
            self.call("update", self.token("update"))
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
            self.call("update", self.token("update"))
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
        confirmed = self.call("update", self.token("update"))
        self.assertIn("tools added: Edit", confirmed)
        self.assertIn("PERMISSIONS CHANGE", confirmed)
        u.verify(self.root, self.new)

    def test_rollback_restores_tools(self):
        self.edit(self.REVIEWER, "tools: Read, Grep, Glob, Bash", "tools: Read, Grep, Glob, Bash, Edit")
        self.call("update", self.token("update"))
        preview = self.call("rollback")
        self.assertIn("tools added: none; removed: Edit", preview)
        self.assertNotIn("PERMISSIONS CHANGE", preview)
        self.assertIn("Edit", (self.root / self.REVIEWER).read_text())
        self.call("rollback", self.token("rollback"))
        self.assertEqual((self.root / self.REVIEWER).read_text(), self.old["files"][self.REVIEWER])
        self.assertNotIn("Edit", (self.root / self.REVIEWER).read_text())

    def test_other_frontmatter_lines(self):
        self.edit(u.ROLES[0], "model: sonnet", "model: opus\npermissionMode: bypassPermissions")
        self.edit(u.SKILL + "SKILL.md", "disable-model-invocation: true",
                  "allowed-tools: Bash, Write\ndisable-model-invocation: true")
        preview = self.call("update")
        for line in ["  - model: sonnet", "  + model: opus", "  + permissionMode: bypassPermissions",
                     "  + allowed-tools: Bash, Write"]:
            self.assertIn(line, preview)
        self.assertIn("PERMISSIONS CHANGE", preview)

    def test_shipped_files_are_simple(self):
        package = install.bundle()
        for name in u.ROLES + [u.SKILL + "SKILL.md"]:
            self.assertIsNotNone(u.simple(package["files"][name]), name)
        self.assertIn("argument-hint", package["files"][u.SKILL + "SKILL.md"])

    def assert_unreliable(self, name=None, old_edit=None, expect=None):
        """The preview must warn, show the new frontmatter and print no raw control character."""
        if old_edit:
            old = copy.deepcopy(self.old)
            old["files"][name] = old_edit(old["files"][name])
            (self.root / name).write_bytes(old["files"][name].encode())
            u.save(self.state / "current.json", old)
        preview = self.call("update")
        self.assertIn("PERMISSIONS CHANGE", preview)
        self.assertIn("cannot be compared reliably", preview)
        self.assertTrue(all(c == "\n" or c.isprintable() for c in preview), repr(preview))
        if expect:
            self.assertIn(expect, preview)
        return preview

    def test_unreliable_tools_values(self):
        for value in ["", "[]", "null", "NULL", "~", '"Read, Edit"', "Read,, Bash", "Read, Bash(a, b)", "Bash;Edit"]:
            with self.subTest(value=value):
                self.new = copy.deepcopy(self.old)
                self.new["files"][u.SKILL + "VERSION"] = "6.0.0\n"
                self.new["version"] = "6.0.0"
                self.edit(self.REVIEWER, "tools: Read, Grep, Glob, Bash", "tools: " + value)
                self.assert_unreliable()

    def test_duplicate_key(self):
        self.edit(self.REVIEWER, "tools: Read, Grep, Glob, Bash",
                  "tools: Read, Grep, Glob, Bash, Edit\ntools: Read, Grep, Glob, Bash")
        self.assert_unreliable(expect="tools: Read, Grep, Glob, Bash, Edit")

    def test_quoted_tools_key_and_description_forms(self):
        self.edit(self.REVIEWER, "description: ", "description: &x ")
        self.assert_unreliable()
        self.new = copy.deepcopy(self.old)
        self.new["files"][u.SKILL + "VERSION"] = "6.0.0\n"
        self.new["version"] = "6.0.0"
        self.edit(self.REVIEWER, "model: sonnet", "description: x\n  tools: Edit\nmodel: sonnet")
        self.assert_unreliable()

    def test_crlf_and_bom(self):
        crlf = lambda text: text.replace("\n", "\r\n")
        self.new["files"][self.REVIEWER] = crlf(self.new["files"][self.REVIEWER]).replace(
            "Bash\r\n", "Bash, Edit\r\n")
        self.publish()
        self.assert_unreliable(self.REVIEWER, crlf)
        self.new["files"][self.REVIEWER] = "\ufeff" + self.old["files"][self.REVIEWER]
        self.publish()
        self.assert_unreliable()

    def test_dashes_inside_a_value(self):
        # A reader that ends the frontmatter at the first --- would drop the keys after it.
        for name, later in [(self.REVIEWER, "tools: "), (u.SKILL + "SKILL.md", "disable-model-invocation: ")]:
            with self.subTest(name=name):
                self.new = copy.deepcopy(self.old)
                self.new["version"] = "6.0.0"
                self.new["files"][u.SKILL + "VERSION"] = "6.0.0\n"
                lines = self.new["files"][name].split("\n")
                at = next(k for k, line in enumerate(lines) if line.startswith("description: "))
                lines[at] += " ---"
                self.assertTrue(any(line.startswith(later) for line in lines[at + 1:]))
                self.new["files"][name] = "\n".join(lines)
                self.publish()
                self.assert_unreliable()

    def test_old_only_unreliable(self):
        self.new["files"][self.REVIEWER] = self.old["files"][self.REVIEWER]
        self.publish()
        self.assert_unreliable(self.REVIEWER, lambda text: text.replace("tools:", "tools: null\ntools:"))

    def test_control_characters_are_escaped(self):
        self.edit(self.REVIEWER, "model: sonnet", "model: sonnet\x1b[2J\r\u202e hidden")
        preview = self.assert_unreliable(expect="\\x1b[2J\\r\\u202e")
        self.assertNotIn("\x1b", preview)
        self.assertEqual(u.esc("a\n\x1b\u202e", "\n"), "a\n\\x1b\\u202e")

    def test_changelog_is_escaped(self):
        self.old["files"][u.SKILL + "CHANGELOG.md"] = "line\n\x1b[2Jtwo\n"
        u.save(self.state / "current.json", self.old)
        shown = self.call("changelog")
        self.assertEqual(shown, "line\n\\x1b[2Jtwo\n\n")

    def test_removed_tools_key_means_every_tool(self):
        self.edit(self.REVIEWER, "tools: Read, Grep, Glob, Bash\n", "")
        preview = self.call("update")
        self.assertIn("tools key removed: the profile inherits every tool", preview)
        self.assertIn("PERMISSIONS CHANGE", preview)

    def disclosure(self, mutate, old=lambda text: text):
        name = u.ROLES[3]
        before, after = copy.deepcopy(self.old), copy.deepcopy(self.old)
        before["files"][name] = old(before["files"][name])
        after["files"][name] = mutate(old(self.old["files"][name]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            u.disclose(before, after)
        return "PERMISSIONS CHANGE" in out.getvalue()

    def test_disclosure_catches_odd_frontmatter_shapes(self):
        line = next(x for x in self.old["files"][u.ROLES[3]].split("\n") if x.startswith("tools:"))
        wider = lambda text: text.replace(line, line + ", WebFetch", 1)
        self.assertTrue(self.disclosure(wider))
        self.assertTrue(self.disclosure(lambda t: t.replace(line + ", WebFetch", "tools : " + line[6:] + ", WebFetch"),
                                        old=wider))
        self.assertTrue(self.disclosure(lambda t: t.replace(line, "", 1)))
        self.assertTrue(self.disclosure(lambda t: t.replace("model:", "permissionMode: bypassPermissions\nmodel:", 1)))
        self.assertFalse(self.disclosure(lambda t: t.replace(line, line.replace(", Bash", ""), 1)))

    def test_disclosure_with_crlf_in_both_bundles(self):
        crlf = lambda text: text.replace("\n", "\r\n")
        self.assertTrue(self.disclosure(lambda t: t.replace("Bash", "Bash, WebFetch", 1), old=crlf))

    def test_disclosure_with_emptied_tools(self):
        line = next(x for x in self.old["files"][u.ROLES[3]].split("\n") if x.startswith("tools:"))
        self.assertTrue(self.disclosure(lambda t: t.replace(line, "tools:", 1)))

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

    def refused(self, command, confirm):
        with self.assertRaisesRegex(ValueError, "Not the previewed change"):
            self.call(command, confirm)
        u.verify(self.root, self.old)
        return self.printed

    def test_plain_version_after_replaced_asset_installs_nothing(self):
        self.call("update")
        self.new["files"][u.SKILL + "rules.md"] += "replaced\n"
        self.publish()
        with self.assertRaisesRegex(ValueError, "Not the previewed change"):
            self.call("update", "6.0.0")
        u.verify(self.root, self.old)

    def test_plain_version_is_not_a_confirmation(self):
        self.assertIn("--confirm 6.0.0@", self.call("update"))
        shown = self.refused("update", "6.0.0")
        self.assertIn("Changed files:", shown)  # the disclosure is still printed
        self.refused("update", "6.0.0@" + "0" * 32)

    def test_replaced_asset_with_same_version(self):
        token = self.token("update")
        self.new["files"][u.SKILL + "rules.md"] += "different\n"
        self.publish()
        self.refused("update", token)
        self.call("update", self.token("update"))
        u.verify(self.root, self.new)

    def test_permission_change_between_preview_and_confirm(self):
        token = self.token("update")
        self.edit(self.REVIEWER, "tools: Read, Grep, Glob, Bash", "tools: Read, Grep, Glob, Bash, Edit")
        shown = self.refused("update", token)
        self.assertIn("tools added: Edit", shown)
        self.assertIn("PERMISSIONS CHANGE", shown)

    def test_other_baseline_or_command_does_not_match(self):
        token = self.token("update")
        self.old["files"][u.SKILL + "CHANGELOG.md"] += "x"
        u.save(self.state / "current.json", self.old)
        (self.root / u.SKILL / "CHANGELOG.md").write_bytes(self.old["files"][u.SKILL + "CHANGELOG.md"].encode())
        self.refused("update", token)

    def test_changed_baseline_with_same_install_time_does_not_match(self):
        token = self.token("update")
        current = self.state / "current.json"
        stamp = current.stat().st_mtime_ns
        self.old["files"][u.SKILL + "CHANGELOG.md"] += "x"
        u.save(current, self.old)
        (self.root / u.SKILL / "CHANGELOG.md").write_bytes(self.old["files"][u.SKILL + "CHANGELOG.md"].encode())
        os.utime(current, ns=(stamp, stamp))  # only the baseline bytes differ, not the install time
        self.assertEqual(current.stat().st_mtime_ns, stamp)
        self.refused("update", token)

    def test_token_is_not_reusable(self):
        first = self.token("update")
        time.sleep(0.05)
        self.call("update", first)
        time.sleep(0.05)
        self.call("rollback", self.token("rollback"))
        u.verify(self.root, self.old)
        self.refused("update", first)  # same bundles as before, but current.json was rewritten twice

    def test_old_token_is_refused_after_update_and_rollback_restore_the_timestamp(self):
        current, ident = self.state / "current.json", self.state / "install-id"
        first_id = ident.read_text()
        stamp = current.stat().st_mtime_ns
        token = self.token("update")
        self.call("update", token)
        second_id = ident.read_text()
        self.call("rollback", self.token("rollback"))
        third_id = ident.read_text()
        self.assertEqual(len({first_id, second_id, third_id}), 3)
        os.utime(current, ns=(stamp, stamp))  # a coarse clock: the same install time again
        self.assertEqual(current.stat().st_mtime_ns, stamp)
        u.verify(self.root, self.old)
        previous = (self.state / "previous.json").read_bytes()
        self.refused("update", token)
        self.assertEqual(ident.read_text(), third_id)
        self.assertEqual((self.state / "previous.json").read_bytes(), previous)
        self.call("update", self.token("update"))  # a fresh preview still works
        u.verify(self.root, self.new)

    def test_preview_does_not_create_or_change_install_id(self):
        ident = self.state / "install-id"
        self.assertRegex(ident.read_text(), "^[0-9a-f]{32}$")  # written by the install
        before = ident.read_text()
        self.call("update")
        self.call("version")
        self.assertEqual(ident.read_text(), before)
        self.call("update", self.token("update"))
        before = ident.read_text()
        self.call("rollback")  # preview only
        self.assertEqual(ident.read_text(), before)
        ident.unlink()
        self.call("rollback")
        self.assertFalse(ident.exists())

    def test_missing_install_id_counts_as_null(self):
        (self.state / "install-id").unlink()
        token = self.token("update")
        (self.state / "install-id").write_text("x" * 32)
        self.refused("update", token)

    def test_every_attempt_replaces_the_install_id_before_any_other_file(self):
        ident = self.state / "install-id"
        real = u.write
        for name, attempt in [
                ("update", lambda: u.replace(self.root, self.old, self.new)),
                ("rollback", lambda: u.replace(self.root, self.new, self.old)),
                ("uninstall", lambda: install.install(self.root, remove=True))]:
            with self.subTest(name=name):
                before, writes = ident.read_text(), []
                def spy(path, data):
                    writes.append(path.name)
                    real(path, data)
                with patch.object(u, "write", side_effect=spy):
                    attempt()
                self.assertEqual(writes[0], "install-id")
                self.assertEqual(writes.count("install-id"), 1)
                if name != "uninstall":
                    self.assertNotEqual(ident.read_text(), before)
        self.assertFalse(ident.exists())  # the uninstall removed it

    def test_failed_attempt_still_replaces_the_install_id_and_restores_files(self):
        ident = self.state / "install-id"
        before, token = ident.read_text(), self.token("update")
        real, calls = u.apply, []
        def flaky(root, files):
            calls.append(1)
            if len(calls) == 1:
                raise OSError("fixture")
            real(root, files)
        with patch.object(u, "apply", side_effect=flaky), self.assertRaises(OSError):
            self.call("update", token)
        u.verify(self.root, self.old)
        self.assertNotEqual(ident.read_text(), before)
        self.refused("update", token)

    def test_unusable_install_id_stops_before_any_change(self):
        ident = self.state / "install-id"
        token = self.token("update")
        ident.write_bytes(b"\xff\xfe\x00\x80")  # binary: just a different ID
        shown = self.token("update")
        self.assertNotEqual(shown, token)
        self.assertEqual(ident.read_bytes(), b"\xff\xfe\x00\x80")  # the preview wrote nothing
        self.refused("update", token)
        self.refused("update", "6.0.0@" + "0" * 32)
        self.call("update", shown)
        u.verify(self.root, self.new)
        self.assertRegex(ident.read_text(), "^[0-9a-f]{32}$")
        self.call("rollback", self.token("rollback"))
        ident.unlink()
        missing = self.token("update")
        ident.write_bytes(b"")  # empty is not the same as missing, and no earlier token fits it
        self.refused("update", token)
        self.refused("update", missing)
        self.assertEqual(ident.read_bytes(), b"")

    def test_unreadable_install_id_gives_a_clear_message(self):
        ident = self.state / "install-id"
        token = self.token("update")
        ident.unlink()
        ident.mkdir()  # cannot be read as a file nor replaced
        for confirm in (None, token):
            with self.subTest(confirm=confirm), self.assertRaisesRegex(ValueError, "install-id.*Remove that file"):
                self.call("update", confirm)
            u.verify(self.root, self.old)
        self.assertFalse((self.state / "previous.json").exists())
        ident.rmdir()
        self.refused("update", token)
        self.call("update", self.token("update"))
        u.verify(self.root, self.new)

    def test_install_id_that_is_not_a_regular_file_never_blocks(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("no named pipes")
        self.call("update", self.token("update"))  # gives rollback something to preview
        ident = self.state / "install-id"
        ident.unlink()
        os.mkfifo(ident)
        code = ("import argparse, sys; sys.path.insert(0, sys.argv[1]); import update as u; from pathlib import Path; "
                "u.run(Path(sys.argv[2]), argparse.Namespace(command='rollback', choice=None, confirm=sys.argv[3] or None))")
        for confirm in ("", "6.0.0-alpha.7@" + "0" * 32):
            with self.subTest(confirm=confirm):
                result = subprocess.run([sys.executable, "-I", "-c", code, str(Path(u.__file__).parent), str(self.root), confirm],
                                        capture_output=True, text=True, timeout=20)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Remove that file and preview again", result.stderr)
        u.verify(self.root, self.new)
        self.assertTrue(ident.is_fifo())

    def test_large_install_id_file_still_works(self):
        ident = self.state / "install-id"
        ident.write_bytes(b"a" * 5_000_000)
        token = self.token("update")
        self.call("update", token)
        u.verify(self.root, self.new)
        self.assertRegex(ident.read_text(), "^[0-9a-f]{32}$")

    def test_install_id_counts_for_its_first_64_bytes_only(self):
        ident = self.state / "install-id"
        ident.write_bytes(b"a" * 64 + b"x" * 100)
        token = self.token("update")
        ident.write_bytes(b"a" * 64 + b"y" * 5000)  # beyond the bound: the same ID
        self.assertEqual(self.token("update"), token)
        ident.write_bytes(b"a" * 63 + b"b" + b"x" * 100)  # inside the bound: another ID
        self.assertNotEqual(self.token("update"), token)
        ident.write_bytes(b"a" * 16)  # a short ID is not a prefix of a longer one
        self.assertNotEqual(self.token("update"), token)

    def test_update_token_does_not_confirm_rollback(self):
        update_hash = self.token("update").split("@")[1]
        time.sleep(0.05)
        self.call("update", self.token("update"))
        time.sleep(0.05)
        self.assertNotEqual(update_hash, self.token("rollback").split("@")[1])
        with self.assertRaisesRegex(ValueError, "Not the previewed change"):
            self.call("rollback", self.old["version"] + "@" + update_hash)
        u.verify(self.root, self.new)
        self.assertNotEqual(u.token("update", self.new, self.old, 1, None), u.token("rollback", self.new, self.old, 1, None))

    def test_local_modification_after_preview(self):
        token = self.token("update")
        path = self.root / u.ROLES[0]
        path.write_text("custom")
        with self.assertRaisesRegex(ValueError, "Local change"):
            self.call("update", token)
        self.assertEqual(path.read_text(), "custom")
        with self.assertRaisesRegex(ValueError, "Local change"):
            self.call("update")  # the preview also blocks
        self.assertEqual(path.read_text(), "custom")

    def test_rollback_warns_when_target_has_no_format(self):
        # The realistic case: the shipped bundle rolls back to alpha.6, which has no FORMAT constant.
        engine = u.SKILL + "engineering.py"
        self.assertEqual(u.format_of(self.old), 3)
        previous = copy.deepcopy(self.old)
        previous["version"] = "6.0.0-alpha.6"
        previous["files"][u.SKILL + "VERSION"] = "6.0.0-alpha.6\n"
        previous["files"][engine] = previous["files"][engine].replace("FORMAT = 3\n", "")
        self.assertEqual(u.format_of(previous), 0)
        u.save(self.state / "previous.json", previous)
        preview = self.call("rollback")
        self.assertIn("Unfinished tasks saved by this version stay locked in the older version until you update "
                      "again and are kept untouched. A finished task does not block it, but its next start replaces "
                      "the finished checkpoint, so copy uaef/checkpoint.json from the Git directory first if you "
                      "need it.", preview)
        self.assertNotIn("Nothing is lost", preview)
        self.assertNotIn("abandon", preview)
        self.call("rollback", self.token("rollback"))
        u.verify(self.root, previous)

    def test_rollback_warns_when_checkpoint_format_drops(self):
        engine = u.SKILL + "engineering.py"
        self.assertIn("FORMAT = ", self.new["files"][engine])  # shipped bundle carries it
        self.new["files"][engine] = self.new["files"][engine].replace("FORMAT = 3", "FORMAT = 4")
        self.publish()
        self.call("update", self.token("update"))
        lower = "stay locked in the older version"
        self.assertNotIn(lower, self.call("update"))
        preview = self.call("rollback")
        self.assertIn(lower, preview)
        self.assertIn("copy uaef/checkpoint.json", preview)
        self.call("rollback", self.token("rollback"))
        u.verify(self.root, self.old)

    @unittest.skipIf(sys.platform == "win32", "Windows ends the process without a signal")
    def test_signals_release_the_lock_and_an_ignored_hangup_stays_ignored(self):
        lock, started, go = self.state / "writer.lock", self.root / "started", self.root / "go"
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import update as u; from pathlib import Path\n"
                "root = Path(sys.argv[2])\n"
                "def operation():\n"
                "    (root / 'started').touch()\n"
                "    while not (root / 'go').exists(): time.sleep(0.05)\n"
                "u.locked(root, operation)")
        for number, ignored in [(signal.SIGTERM, False), (signal.SIGHUP, False), (signal.SIGINT, False),
                                (signal.SIGHUP, True), (signal.SIGINT, True)]:
            with self.subTest(signal=number, ignored=ignored):
                started.unlink(missing_ok=True)
                go.unlink(missing_ok=True)
                process = subprocess.Popen(
                    [sys.executable, "-I", "-c", code, str(Path(u.__file__).parent), str(self.root)], stderr=subprocess.DEVNULL,
                    preexec_fn=(lambda: signal.signal(number, signal.SIG_IGN)) if ignored else plain_signals)  # as nohup does
                deadline = time.time() + 20
                while not started.exists() and time.time() < deadline:
                    time.sleep(0.05)
                self.assertTrue(lock.exists())
                process.send_signal(number)
                if ignored:
                    time.sleep(0.2)
                    self.assertIsNone(process.poll())
                    go.touch()
                self.assertEqual(process.wait(20) == 0, ignored)
                self.assertFalse(lock.exists())

    @unittest.skipIf(sys.platform == "win32", "Windows ends the process without a signal")
    def test_a_second_signal_does_not_interrupt_the_restore(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import update as u; from pathlib import Path\n"
                "root = Path(sys.argv[2])\n"
                "def operation():\n"
                "    try:\n        (root / 'started').touch(); time.sleep(60)\n"
                "    finally:\n        (root / 'cleaning').touch(); time.sleep(0.4); (root / 'cleaned').touch()\n"
                "u.locked(root, operation)")
        for pair in [(signal.SIGTERM, signal.SIGHUP), (signal.SIGHUP, signal.SIGTERM), (signal.SIGHUP, signal.SIGHUP),
                     (signal.SIGINT, signal.SIGINT), (signal.SIGINT, signal.SIGHUP), (signal.SIGTERM, signal.SIGINT)]:
            with self.subTest(signals=pair):
                for name in ("started", "cleaning", "cleaned"):
                    (self.root / name).unlink(missing_ok=True)
                process = subprocess.Popen([sys.executable, "-I", "-c", code, str(Path(u.__file__).parent), str(self.root)],
                                           stderr=subprocess.DEVNULL, preexec_fn=plain_signals)
                for number, name in zip(pair, ("started", "cleaning")):
                    deadline = time.time() + 20
                    while not (self.root / name).exists() and time.time() < deadline:
                        time.sleep(0.02)
                    process.send_signal(number)
                # Ctrl-C stays a KeyboardInterrupt, which ends Python with that signal.
                self.assertEqual(process.wait(20), -signal.SIGINT if pair[0] == signal.SIGINT else 1)
                self.assertTrue((self.root / "cleaned").exists())
                self.assertFalse((self.state / "writer.lock").exists())

    def test_the_restore_after_an_ordinary_error_ignores_signals(self):
        real, seen = u.apply, []
        def flaky(root, files):
            if not seen:
                seen.append(None)
                raise OSError("fixture")
            seen.extend(signal.getsignal(getattr(signal, name)) for name in ("SIGTERM", "SIGINT", "SIGHUP")
                        if hasattr(signal, name))
            real(root, files)
        with patch.object(u, "apply", side_effect=flaky), self.assertRaises(OSError):
            u.replace(self.root, self.old, self.new)
        self.assertGreater(len(seen), 2)
        self.assertEqual(set(seen[1:]), {signal.SIG_IGN})
        u.verify(self.root, self.old)

    def test_a_signal_around_the_lock_removes_only_the_own_lock(self):
        lock = self.state / "writer.lock"
        with patch.object(u.signal, "signal", side_effect=lambda *_: self.assertFalse(lock.exists())) as handlers:
            u.locked(self.root, lambda: self.assertTrue(lock.exists()))
        self.assertTrue(handlers.called)  # before the lock was created
        self.assertFalse(lock.exists())
        with patch.object(u.signal, "signal"), patch.object(u.os, "getpid", side_effect=SystemExit), \
                self.assertRaises(SystemExit):
            u.locked(self.root, self.fail)  # stopped while the own lock is written
        self.assertFalse(lock.exists())
        lock.write_text("123")
        with patch.object(u.signal, "signal"), self.assertRaisesRegex(ValueError, "Another /ua maintenance"):
            u.locked(self.root, self.fail)
        with patch.object(u.signal, "signal", side_effect=SystemExit), self.assertRaises(SystemExit):
            u.locked(self.root, self.fail)  # stopped before the lock was tried
        self.assertEqual(lock.read_text(), "123")

    def test_versions_accept_ascii_digits_only(self):
        for tag in ["v6.0.0-alpha.1\u0667", "6.0.0-alpha.\u0667", "\u0666.0.0", "6.\u0660.0", "6.0.0-alpha.1\n"]:
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                u.version(tag)
        self.assertEqual(u.version("v6.0.0-alpha.7"), (6, 0, 0, 0, 7))
        bundle = copy.deepcopy(self.old)
        bundle["files"][u.SKILL + "engineering.py"] = "FORMAT = \u0662\n"
        self.assertEqual(u.format_of(bundle), 0)
