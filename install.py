"""Install /ua for the current Claude Code user."""
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Osman Koc
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import update as u


def bundle():
    files = {}
    for name in u.FILES:
        src = BASE / name
        if name in u.ROLES:
            src = BASE / "templates" / name
        elif name.endswith("/rules.md"):
            src = BASE / "templates/AGENTS.md"
        elif not name.endswith("/SKILL.md"):
            src = BASE / Path(name).name
        files[name] = src.read_text(encoding="utf8")
    result = dict(version=files[u.SKILL + "VERSION"].strip(), checkpoint=1, files=files)
    u.validate(result)
    return result


def install(root, remove=False):
    state = u.safe(root, "ua-state")
    manifest = state / "current.json"
    if manifest.exists():
        old = u.read(manifest)
        u.verify(root, old)
        if remove:
            u.replace(root, old, None)
            for name in ["previous.json", "channel", "last-stable", "last-beta", "install-id"]:
                (state / name).unlink(missing_ok=True)
            print("Removed /ua")
        else:
            u.require(old == bundle(), "Use /ua update or uninstall before a manual upgrade")
            print("Installed 0 files")
        return
    u.require(not remove, "No managed /ua installation")
    u.require(not os.path.lexists(root / "commands/ua.md"), "Existing /ua command")
    package = bundle()
    legacy = {}
    if u.safe(root, "skills/uae/SKILL.md").exists():
        for name, digest in u.read(BASE / "legacy.json").items():
            path = u.safe(root, name)
            content = path.read_bytes()
            u.require(hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest() == digest,
                      f"Modified legacy file: {name}")
            legacy[path] = content
    for name in u.FILES:
        path = u.safe(root, name)
        u.require(not path.exists() or path in legacy, f"Conflict: {path}")
    try:
        for path in legacy:
            path.unlink()
        u.replace(root, None, package)
    except BaseException:
        for path, data in legacy.items():
            path.write_bytes(data)
        raise
    print("Installed /ua", package["version"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--uninstall", action="store_true")
    mode.add_argument("--package", action="store_true")
    args = parser.parse_args()
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser().resolve()
    try:
        if args.package:
            print(json.dumps(bundle()))
        else:
            u.locked(root, lambda: install(root, args.uninstall))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
