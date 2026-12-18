"""Local engineering workflow. Python 3.10+, Git, no external dependencies."""
import argparse
import json
import os
import re
import subprocess
import sys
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
        return ["direct"]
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


def save(state, task):
    temp = state.with_suffix(".tmp")
    temp.write_text(json.dumps(task, indent=2), encoding="utf8")
    os.replace(temp, state)


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    for command in ["setup", "status", "resume", "submit", "rework", "accept"]:
        actions.add_parser(command)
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
    lock.touch(exist_ok=False)
    try:
        task = json.loads(state.read_text(encoding="utf8")) if state.exists() else {}
        head = git("rev-parse", "HEAD")
        branch = git("symbolic-ref", "--short", "HEAD")
        dirty = bool(git("status", "--porcelain"))
        if action in ("status", "resume"):
            print(json.dumps(dict(task=task, branch=branch, head=head, dirty=dirty,
                                  candidate_current=not dirty and head == task.get("sha")
                                  and branch == task.get("branch")), indent=2))
            return
        require(not dirty, "Commit or preserve changes first")
        if action == "start":
            require(not task or task["stage"] == "done", "Task already active")
            require(re.fullmatch(r"[A-Za-z0-9._-]+", args.ticket) and args.criteria.strip(),
                    "Provide a ticket ID and acceptance criteria")
            task = dict(ticket=args.ticket, criteria=args.criteria, branch=branch,
                        base=head, stage="active", risk=args.risk, size=args.size,
                        roles=route(args.size, args.risk))
        else:
            require(task.get("branch") == branch, "Missing task or wrong branch")
            if action == "submit":
                require(task["stage"] == "active" and head != task["base"], "Need a new commit")
                git("merge-base", "--is-ancestor", task["base"], head)
                task.update(stage="review", sha=head, reviews={}, checks=[])
            elif action == "rework":
                require(task["stage"] == "review", "No candidate")
                task.update(stage="active")
                for key in ["checks", "reviews", "sha"]:
                    del task[key]
            else:
                require(task["stage"] == "review" and task["sha"] == head, "Stale or missing candidate")
                if action == "check":
                    require(args.argv, "Provide a trusted local check command")
                    if args.junit:
                        require(not os.path.lexists(args.junit), "Use a new report path")
                    entry = dict(suite=args.label, exit=None)
                    task["checks"].append(entry)
                    save(state, task)
                    result = subprocess.run(args.argv)
                    require(head == git("rev-parse", "HEAD")
                            and branch == git("symbolic-ref", "--short", "HEAD")
                            and not git("status", "--porcelain"), "Checkout changed")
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
                    and branch == git("symbolic-ref", "--short", "HEAD")
                    and not git("status", "--porcelain"), "Check failed or checkout changed")
    finally:
        lock.unlink()


if __name__ == "__main__":
    try:
        main()
    except (ET.ParseError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
