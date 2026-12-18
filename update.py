"""Personal /ua lifecycle. Release assets contain only fixed, reviewed file names."""
import argparse
import hashlib
import json
import os
import re
import signal
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = "osman-koc/universal-agentic-engineering"
SKILL = "skills/ua/"
ROLES = ["agents/uaef-" + role + ".md" for role in ("developer", "reviewer", "security", "tester")]
FILES = ROLES + [SKILL + name for name in
                 ("engineering.py", "rules.md", "update.py", "CHANGELOG.md", "VERSION", "SKILL.md")]
LIMIT = 2_000_000


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def version(tag):
    match = re.fullmatch(r"v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(alpha|beta|rc)\.(0|[1-9]\d*))?", tag)
    require(match, "Unsupported version")
    a, b, c, phase, n = match.groups()
    return (int(a), int(b), int(c), ("alpha", "beta", "rc", None).index(phase), int(n or 0))


def validate(bundle):
    require(bundle["checkpoint"] == 1, "Unsupported checkpoint format. Manual migration required.")
    files = bundle["files"]
    require(set(files) == set(FILES) and all(isinstance(v, str) and v.strip() for v in files.values()),
            "Invalid bundle layout")
    tag = bundle["version"]
    version(tag)
    require(files[SKILL + "VERSION"].strip() == tag and "name: ua\n" in files[SKILL + "SKILL.md"],
            "Bundle identity mismatch")
    for name in FILES:
        if name.endswith(".py"):
            compile(files[name], name, "exec")
    return tag


def front(text):
    """Frontmatter as key -> its lines (continuations included), without description."""
    lines = text.split("\n")
    blocks, key = {}, None
    if lines[0] == "---" and "---" in lines[1:]:
        for line in lines[1:lines.index("---", 1)]:
            if line[:1] not in (" ", "\t", "-") and ":" in line:
                key = line.split(":")[0].strip()
                blocks[key] = []
            if key:
                blocks[key].append(line)
    blocks.pop("description", None)
    return blocks


def tools(lines):
    text = "\n".join(lines).split(":", 1)[1]
    return {re.sub(r"^[\s-]+", "", t).strip(" []'\"") for t in re.split(r"[,\n]", text)} - {""}


def disclose(old, new):
    """Print frontmatter and file changes between two bundles, permissions first."""
    risky = False
    print("Frontmatter changes (description ignored):")
    for name in FILES:
        if not (name in ROLES or name == SKILL + "SKILL.md"):
            continue
        before, after = front(old["files"][name]), front(new["files"][name])
        out = []
        for key in sorted(before.keys() | after.keys()):
            if before.get(key) == after.get(key):
                continue
            if key == "tools" and key in before and key in after:
                added, removed = tools(after[key]) - tools(before[key]), tools(before[key]) - tools(after[key])
                out.append(f"  tools added: {', '.join(sorted(added)) or 'none'}; "
                           f"removed: {', '.join(sorted(removed)) or 'none'}")
                risky = risky or bool(added)
                continue
            if key == "tools":
                out.append("  tools key " + ("removed: the profile inherits every tool"
                                             if key in before else "added: the profile is restricted"))
                risky = risky or key in before
                continue
            out += ["  - " + line for line in before.get(key, []) if line not in after.get(key, [])]
            out += ["  + " + line for line in after.get(key, []) if line not in before.get(key, [])]
            risky = True
        print("\n".join([name + (":" if out else ": unchanged")] + out))
    changed = [n for n in FILES if old["files"][n] != new["files"][n]]
    print("Changed files:", ", ".join(changed) or "none")
    print("A profile without a tools key inherits every tool.")
    if risky:
        print("PERMISSIONS CHANGE: review the frontmatter changes above before confirming.")


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data.encode())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save(path, value):
    write(path, json.dumps(value))


def safe(root, name):
    path = root
    for part in Path(name).parts:
        path /= part
        require(not path.is_symlink() and path.resolve() == path, f"Unexpected link: {path}")
    return path


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "UAEF-updater"})
    with urllib.request.urlopen(request, timeout=5) as response:
        data = response.read(LIMIT + 1)
    require(len(data) <= LIMIT, "Response too large")
    return data


def latest(channel):
    rows = json.loads(get(f"https://api.github.com/repos/{REPO}/releases?per_page=100"))
    candidates = []
    for row in rows:
        tag = row["tag_name"]
        if row["draft"] or not tag.startswith("v"):
            continue
        try:
            key = version(tag)
        except ValueError:
            continue
        if channel == "stable" and (row["prerelease"] or key[3] != 3):
            continue
        for asset in row["assets"]:
            if asset["name"] == "ua.json":
                candidates.append((key, tag[1:], asset.get("digest")))
    return max(candidates, default=None, key=lambda item: item[0])


def download(tag, digest):
    version(tag)
    data = get(f"https://github.com/{REPO}/releases/download/v{tag}/ua.json")
    require(digest == "sha256:" + hashlib.sha256(data).hexdigest(), "Missing or invalid GitHub digest")
    package = json.loads(data)
    require(validate(package) == tag, "Release mismatch")
    return package


def verify(root, bundle):
    validate(bundle)
    for name, content in bundle["files"].items():
        target = safe(root, name)
        require(target.is_file() and target.read_bytes() == content.encode(), f"Local change: {name}")


def apply(root, files):
    for name in FILES:
        path = safe(root, name)
        if files is None:
            path.unlink(missing_ok=True)
        else:
            write(path, files[name])


def replace(root, old, new):
    state = safe(root, "ua-state")
    if new:
        validate(new)
    if old:
        verify(root, old)
    else:
        for name in FILES:
            require(not safe(root, name).exists(), f"Conflict: {name}")
    previous = state / "previous.json"
    prior = previous.read_bytes() if previous.exists() else None
    try:
        apply(root, new["files"] if new else None)
        if new:
            verify(root, new)
            if old:
                save(previous, old)
            save(state / "current.json", new)
        else:
            (state / "current.json").unlink()
    except BaseException:  # an interrupt must not leave a half-installed bundle
        apply(root, old["files"] if old else None)
        if prior is None:
            previous.unlink(missing_ok=True)
        else:
            write(previous, prior.decode())
        raise


def run(root, args):
    state = safe(root, "ua-state")
    old = read(state / "current.json")
    current = validate(old)
    command = args.command
    pref = state / "channel"
    channel = pref.read_text().strip() if pref.exists() else "stable"
    require(channel in ("stable", "beta"), "Invalid channel")
    if args.choice:
        require(command == "channel", "Unexpected argument")
        write(pref, args.choice)
        channel = args.choice
    if command in ("version", "channel"):
        print(current, channel)
        return
    if command == "changelog":
        print(old["files"][SKILL + "CHANGELOG.md"])
        return
    if command == "rollback":
        package = read(state / "previous.json")
        tag = validate(package)
    else:
        stamp = state / ("last-" + channel)
        if command == "daily":
            if os.getenv("UA_NO_UPDATE_CHECK") == "1":
                return
            now = time.time()
            if stamp.exists() and 0 <= now - stamp.stat().st_mtime < 86400:
                return
            write(stamp, str(now))
        result = latest(channel)
        if not result or result[0] <= version(current):
            if command != "daily":
                print("No newer release on", channel)
            return
        _, tag, digest = result
    print(f"{command}: {current} -> {tag} ({channel})")
    if command in ("check-update", "daily"):
        print("Use /ua update to preview")
        return
    if command == "update":
        package = download(tag, digest)
    disclose(old, package)
    if not args.confirm:
        print("Preview only. Replaces personal skill and four agents. Project files stay unchanged.")
        return
    require(args.confirm == tag, "Version changed. Preview again.")
    replace(root, old, package)
    print("Installed", tag)


def locked(root, operation):
    state = safe(root, "ua-state")
    state.mkdir(parents=True, exist_ok=True)
    lock = state / "writer.lock"
    try:
        with lock.open("x", encoding="utf8") as stream:
            stream.write(str(os.getpid()))
    except FileExistsError:
        raise ValueError(f"Another /ua maintenance command is running. If not, remove {lock}") from None
    signal.signal(signal.SIGTERM, lambda signum, _frame: sys.exit(f"Interrupted by signal {signum}"))
    try:
        operation()
    finally:
        lock.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["version", "changelog", "channel", "daily",
                                           "check-update", "update", "rollback"])
    parser.add_argument("choice", nargs="?", choices=["stable", "beta"])
    parser.add_argument("--confirm")
    options = parser.parse_args()
    base = Path(__file__).resolve().parents[2]
    try:
        require(Path(__file__).resolve() == base / SKILL / "update.py", "Run the installed updater")
        locked(base, lambda: run(base, options))
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as exc:
        if options.command != "daily":
            sys.exit(str(exc))
