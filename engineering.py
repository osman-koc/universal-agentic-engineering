"""Local engineering workflow. Python 3.10+, Git, no external dependencies."""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = Path(__file__).resolve().parent


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def route(size, risk):
    if risk == "high":
        return ["developer", "tester", "security"]
    if size == "S" and risk == "low":
        return ["developer"]
    if size == "L" or risk == "medium":
        return ["developer", "tester"]
    return ["developer", "reviewer"]


def install(root):
    for src in sorted((BASE / "templates").rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(BASE / "templates")
        if rel.parts[0] == "agents":
            rel = Path(".claude") / rel
        elif rel.parts[0] == "engineering":
            rel = Path(".claude/skills") / rel
        target = root / rel
        parent = root
        for part in rel.parts[:-1]:
            parent /= part
            require(not parent.is_symlink() and parent.resolve() == parent, "Unsafe template directory")
            parent.mkdir(exist_ok=True)
        try:
            with target.open("xb") as stream:
                stream.write(src.read_bytes())
            print("Created", rel)
        except FileExistsError:
            print("Preserved, check manually", rel)


def current_branch():
    """Branch name, or None on a detached HEAD."""
    result = subprocess.run(["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
                            text=True, capture_output=True)
    return result.stdout.strip() or None


def is_dirty():
    """Uncommitted work, ignoring the worktrees Claude Code creates for agents."""
    return bool(git("status", "--porcelain", "--", ".", ":(exclude).claude/worktrees"))


def acquire(lock):
    try:
        with lock.open("x", encoding="utf8") as stream:
            stream.write(str(os.getpid()))
    except FileExistsError:
        owner = lock.read_text(encoding="utf8") or "unknown"
        raise ValueError(f"Another command holds the writer lock (PID {owner}). "
                         f"If that process is gone, remove {lock}") from None


def interrupted(signum, _frame):
    # Raising lets subprocess.run stop the check and main release the lock.
    sys.exit(f"Interrupted by signal {signum}")


def save(state, task):
    temp = state.with_suffix(".tmp")
    temp.write_text(json.dumps(task, indent=2), encoding="utf8")
    os.replace(temp, state)


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    for command in ["setup", "status", "resume", "submit", "rework", "accept"]:
        actions.add_parser(command)
    abandon = actions.add_parser("abandon")
    abandon.add_argument("reason")
    start = actions.add_parser("start")
    start.add_argument("ticket")
    start.add_argument("size", choices=["S", "M", "L"])
    start.add_argument("risk", choices=["low", "medium", "high"])
    start.add_argument("criteria")
    check = actions.add_parser("check")
    check.add_argument("--junit", type=Path, help="Fresh JUnit XML report from a trusted suite")
    check.add_argument("--label", required=True, help="Non-sensitive test suite identifier")
    check.add_argument("argv", nargs=argparse.REMAINDER)
    review = actions.add_parser("review")
    review.add_argument("role", choices=["tester", "security", "reviewer"])
    review.add_argument("sha")
    review.add_argument("evidence")
    args = parser.parse_args()
    action = args.action
    root = Path(git("rev-parse", "--show-toplevel")).resolve()
    require(Path.cwd().resolve() == root, "Run from the repository root")
    if action == "setup":
        return install(root)
    directory = Path(git("rev-parse", "--absolute-git-dir")) / "uaef"
    directory.mkdir(exist_ok=True)
    state = directory / "checkpoint.json"
    lock = directory / "writer.lock"
    reading = action in ("status", "resume")
    if not reading:
        signal.signal(signal.SIGTERM, interrupted)
        acquire(lock)
    try:
        task = json.loads(state.read_text(encoding="utf8")) if state.exists() else {}
        head = git("rev-parse", "HEAD")
        branch = current_branch()
        dirty = is_dirty()
        if reading:
            print(json.dumps(dict(task=task, branch=branch, head=head, dirty=dirty,
                                  writer_active=lock.exists(),
                                  candidate_current=not dirty and head == task.get("sha")
                                  and branch == task.get("branch")), indent=2))
            return
        if action == "abandon":
            require(task and task["stage"] != "done", "No active task")
            require(args.reason.strip(), "Provide a reason")
            # Moved aside, so older versions can also start the next task.
            save(state, dict(task, abandoned=args.reason))
            os.replace(state, directory / f"abandoned-{task['ticket']}-{time.time_ns()}.json")
            print(task["ticket"], "abandoned")
            return
        require(branch, "Detached HEAD. Switch to a branch first")
        require(not dirty, "Commit or preserve changes first")
        if action == "start":
            require(not task or task["stage"] == "done",
                    "Task already active. Finish it or use abandon")
            require(re.fullmatch(r"[A-Za-z0-9._-]+", args.ticket) and args.criteria.strip(),
                    "Provide a ticket ID and acceptance criteria")
            task = dict(ticket=args.ticket, criteria=args.criteria, branch=branch,
                        base=head, stage="active", risk=args.risk, size=args.size,
                        roles=route(args.size, args.risk))
        else:
            require(task.get("branch") == branch, "Missing task or wrong branch")
            if action == "submit":
                require(task["stage"] == "active" and head != task["base"], "Need a new commit")
                require(subprocess.call(["git", "merge-base", "--is-ancestor", task["base"], head]) == 0,
                        "Candidate does not contain the task base")
                task.update(stage="review", sha=head, reviews={}, checks=[])
            elif action == "rework":
                require(task["stage"] == "review", "No candidate")
                # Keep the rejected evidence visible. It never counts toward acceptance.
                task.setdefault("attempts", []).append(
                    {key: task.pop(key) for key in ["sha", "checks", "reviews"]})
                task.update(stage="active")
            else:
                require(task["stage"] == "review" and task["sha"] == head, "Stale or missing candidate")
                if action == "check":
                    if args.argv[:1] == ["--"]:
                        args.argv = args.argv[1:]
                    require(args.argv, "Provide a trusted local check command")
                    if args.junit:
                        require(not os.path.lexists(args.junit), "Use a new report path")
                    entry = dict(suite=args.label, exit=None)
                    task["checks"].append(entry)
                    save(state, task)
                    try:
                        result = subprocess.run(args.argv)
                    except OSError:
                        # Nothing ran, so a mistyped command is no evidence either way.
                        task["checks"].pop()
                        save(state, task)
                        raise
                    require(head == git("rev-parse", "HEAD")
                            and branch == current_branch()
                            and not is_dirty(), "Checkout changed")
                    if args.junit and result.returncode == 0:
                        report = ET.parse(args.junit).getroot()
                        cases = list(report.iter("testcase"))
                        ran = sum(case.find("skipped") is None for case in cases)
                        require(ran > 0, "No executed tests")
                        require(not any(node.tag in ("failure", "error") for node in report.iter()),
                                "JUnit reported failures")
                        entry["executed"] = ran
                    entry["exit"] = result.returncode
                if action == "review":
                    require(args.sha == head and args.role in task["roles"] and args.evidence.strip(),
                            "Invalid review, role or SHA")
                    task["reviews"][args.role] = args.evidence
                if action == "accept":
                    require(task["checks"] and all(c["exit"] == 0 for c in task["checks"]),
                            "Missing or failed check. Use rework before resubmitting.")
                    required = set(task["roles"]) - {"developer", "direct"}
                    require(required <= task["reviews"].keys(), "Missing review")
                    task["stage"] = "done"
        save(state, task)
        print(task["ticket"], task["stage"], task["roles"])
        if action == "check":
            require(result.returncode == 0 and head == git("rev-parse", "HEAD")
                    and branch == current_branch()
                    and not is_dirty(), "Check failed or checkout changed")
    finally:
        if not reading:
            lock.unlink()


if __name__ == "__main__":
    try:
        main()
    except (ET.ParseError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
