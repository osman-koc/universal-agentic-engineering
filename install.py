"""Install the personal Claude Code /uae skill without changing any repository."""
import argparse
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent


def bundle():
    skill = Path("skills/uae")
    files = {
        skill / "engineering.py": BASE / "engineering.py",
        skill / "rules.md": BASE / "templates/AGENTS.md",
    }
    for role in ("developer", "reviewer", "security", "tester"):
        rel = Path("agents") / f"uaef-{role}.md"
        files[rel] = BASE / "templates" / rel
    files[skill / "SKILL.md"] = BASE / skill / "SKILL.md"
    return {path: source.read_bytes() for path, source in files.items()}


def install(root, remove=False):
    files = bundle()
    pending = []
    if not remove and os.path.lexists(root / "commands/uae.md"):
        raise ValueError("Existing /uae command would be shadowed")
    for rel, data in files.items():
        target = root / rel
        node = root
        for part in rel.parts:
            node /= part
            if node.is_symlink() or node.resolve() != node:
                raise ValueError(f"Unexpected link: {node}")
        exists = target.exists()
        if exists and (not target.is_file() or target.read_bytes() != data):
            raise ValueError(f"Conflict: {target}. Back up and reconcile manually.")
        if exists == remove:
            pending.append((target, data))
    if remove:
        for target, _ in reversed(pending):
            target.unlink()
    else:
        for target, data in pending:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                out.write(data)
    print("Removed" if remove else "Installed", len(pending), "files in", root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    config = os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"
    try:
        install(Path(config).expanduser().resolve(), args.uninstall)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
