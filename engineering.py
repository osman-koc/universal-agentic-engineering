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
FORMAT = 2
TICKET = re.compile(r"[A-Za-z0-9._-]+")
LOCKED = "locked: finish with /ua 6.0.0-alpha.7 or newer, or abandon"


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


def gate_states(task):
    """Label -> Passed, Failed or NotRun for declared gates and every recorded check."""
    found = {label: [] for label in task.get("gates", [])}
    for check in task.get("checks", []):
        code = check["exit"]
        found.setdefault(check["suite"], []).append(
            "NotRun" if code is None else "Passed" if code == 0 else "Failed")
    return {label: "Failed" if "Failed" in seen else "NotRun" if "NotRun" in seen or not seen
            else "Passed" for label, seen in found.items()}


def agent_branches(task):
    """Next unused uaef/TICKET-N name and the existing agent branches of the active task."""
    if not task or task["stage"] == "done":
        return None, {}
    ticket = task["ticket"]
    refs = {}
    for line in git("for-each-ref", "--format=%(refname) %(objectname)").splitlines():
        name, sha = line.split()
        refs[name] = sha
    pattern = re.compile(rf"uaef/{re.escape(ticket)}-\d+(-[^0-9].*)?")
    found = {name[11:]: sha for name, sha in refs.items()
             if name.startswith("refs/heads/") and pattern.fullmatch(name[11:])}

    # Case-insensitive file systems make uaef/T1-1 and uaef/t1-1 the same name.
    lower = [ref.lower() for ref in refs]
    if "refs/heads/uaef" in lower:
        return None, found  # a branch named uaef makes every uaef/... name impossible

    def used(name):
        head = "refs/heads/" + name.lower()
        return any(ref == head or ref.startswith((head + "-", head + "/")) or ref.endswith("/" + name.lower())
                   for ref in lower)
    number = 1
    while used(f"uaef/{ticket}-{number}"):
        number += 1
    return f"uaef/{ticket}-{number}", found


def isolation():
    """Passive report of what this process can write outside its worktree. Never writes."""
    top = Path(git("rev-parse", "--show-toplevel")).resolve()
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    main = common.parent if common.name == ".git" else None
    paths = [main] if main else []
    paths += [common / "hooks"] if (common / "hooks").exists() else []
    paths.append(common / "config")
    if top not in (BASE, *BASE.parents):
        paths.append(BASE)
    writable = [str(path) for path in paths if os.access(path, os.W_OK)]
    unknown = False
    for directory in ([main] if main else []) + [common / "hooks"]:
        # One level, files only: a writable file stays writable inside a locked directory.
        try:
            files = [item for item in directory.iterdir() if item.is_file()]
        except FileNotFoundError:
            continue
        except OSError:
            unknown = True
            continue
        writable += [str(item) for item in files if os.access(item, os.W_OK)][:1]
    level = ("shared" if top == main else
             "restricted" if main and not writable and not unknown else "worktree")
    # A diagnostic from permission bits as this process sees them, never an authorization.
    print(json.dumps(dict(worktree=str(top), main_checkout=str(main) if main else None,
                          level=level, enforcement="unverified", writable_outside=writable), indent=2))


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


def locked_stage(task):
    """The stage older versions see: plain done, so they may start the next task, else the lock text."""
    return "done" if task["stage"] == "done" else LOCKED


def well_formed(task):
    """True when every field the commands read has the shape older versions wrote."""
    text = lambda value: isinstance(value, str) and value
    strings = lambda value: isinstance(value, list) and all(isinstance(item, str) for item in value)
    ok = (isinstance(task, dict) and all(text(task.get(key)) for key in ("ticket", "branch", "base"))
          and TICKET.fullmatch(task["ticket"]) is not None
          and task.get("stage") in ("active", "review", "done") and strings(task.get("roles"))
          and isinstance(task.get("attempts", []), list))
    if ok and "gates" in task:
        try:
            require(strings(task["gates"]), "gates")
            check_gates(task["gates"])
        except ValueError:
            ok = False
    # Released versions write these only from submit on, but when present they must be sound.
    for key in ("sha", "checks", "reviews"):
        ok = ok and (key in task or task["stage"] == "active")
    if ok:
        checks, reviews = task.get("checks", []), task.get("reviews", {})
        ok = (isinstance(task.get("sha", ""), str) and isinstance(checks, list) and isinstance(reviews, dict)
              and all(isinstance(c, dict) and isinstance(c.get("suite"), str) and "exit" in c
                      and (c["exit"] is None or type(c["exit"]) is int)
                      and isinstance(c.get("started", True), bool) for c in checks)
              and all(isinstance(k, str) and isinstance(v, str) for k, v in reviews.items()))
    return ok


def load(state):
    """The task of a flat (older) or wrapped checkpoint. A damaged or newer file is never guessed."""
    if not state.exists():
        return {}
    damaged = f"The checkpoint {state} is damaged. The owner must inspect it or move it aside. Nothing was changed."
    try:
        data = json.loads(state.read_text(encoding="utf8"))
    except ValueError:
        raise ValueError(damaged) from None
    require(isinstance(data, dict), damaged)
    if "format" not in data:
        require(well_formed(data), damaged)
        return data
    require(not (type(data["format"]) is int and data["format"] > FORMAT),
            f"Checkpoint format {data['format']} is not supported by this /ua (format {FORMAT}). "
            "Update /ua. The checkpoint was left untouched.")
    task = data.get("task")
    require(type(data["format"]) is int and data["format"] == FORMAT and well_formed(task)
            and "gates" in task and data.get("ticket") == task["ticket"]
            and data.get("stage") == locked_stage(task), damaged)
    return task


def save(state, task):
    if "gates" in task:
        # Older versions see no branch and a stage they cannot act on, so they refuse and
        # keep the file.
        task = dict(format=FORMAT, ticket=task["ticket"], stage=locked_stage(task), task=task)
    temp = state.with_suffix(".tmp")
    temp.write_text(json.dumps(task, indent=2), encoding="utf8")
    os.replace(temp, state)


def check_gates(gates):
    require(gates and all(g and g == g.strip() for g in gates) and len(set(gates)) == len(gates),
            "Declare each required gate once with --gate LABEL, no blank labels")


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    for command in ["setup", "isolation", "status", "resume", "submit", "rework", "accept"]:
        actions.add_parser(command)
    abandon = actions.add_parser("abandon")
    abandon.add_argument("reason")
    start = actions.add_parser("start")
    start.add_argument("ticket")
    start.add_argument("size", choices=["S", "M", "L"])
    start.add_argument("risk", choices=["low", "medium", "high"])
    start.add_argument("criteria")
    start.add_argument("--gate", action="append", default=[], help="Required check label, repeatable")
    adopt = actions.add_parser("adopt", help="Declare gates for a task started without any")
    adopt.add_argument("--gate", action="append", default=[], help="Required check label, repeatable")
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
    if action == "isolation":
        return isolation()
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
        task = load(state)
        head = git("rev-parse", "HEAD")
        branch = current_branch()
        dirty = is_dirty()
        if reading:
            name, existing = agent_branches(task)
            policy = None if not task else "gates" if "gates" in task else "legacy"
            print(json.dumps(dict(task=task, policy=policy, branch=branch, head=head, dirty=dirty,
                                  gates=gate_states(task), agent_branch=name, agent_branches=existing,
                                  writer_active=lock.exists(),
                                  candidate_current=not dirty and head == task.get("sha")
                                  and branch == task.get("branch")), indent=2))
            return
        require(action == "abandon" or "abandoned" not in task,
                "Abandon was interrupted. Run abandon again.")
        if action == "abandon":
            require(task and task["stage"] != "done", "No active task")
            require(args.reason.strip(), "Provide a reason")
            # Moved aside, so older versions can also start the next task.
            save(state, dict(task, abandoned=task.get("abandoned", args.reason)))
            os.replace(state, directory / f"abandoned-{task['ticket']}-{time.time_ns()}.json")
            print(task["ticket"], "abandoned")
            return
        require(branch, "Detached HEAD. Switch to a branch first")
        require(not dirty, "Commit or preserve changes first")
        if action == "start":
            require(not task or task["stage"] == "done",
                    "Task already active. Finish it or use abandon")
            require(TICKET.fullmatch(args.ticket) and args.criteria.strip(),
                    "Provide a ticket ID and acceptance criteria")
            require(subprocess.run(["git", "check-ref-format", f"refs/heads/uaef/{args.ticket}-1"],
                                   capture_output=True).returncode == 0,
                    "Ticket cannot form a valid branch name")
            check_gates(args.gate)
            task = dict(ticket=args.ticket, criteria=args.criteria, branch=branch,
                        base=head, stage="active", risk=args.risk, size=args.size,
                        roles=route(args.size, args.risk), gates=args.gate)
        else:
            require(task.get("branch") == branch, "Missing task or wrong branch")
            if action == "adopt":
                require(task["stage"] in ("active", "review") and "gates" not in task,
                        "Only an active or review task without declared gates can adopt gates. "
                        "Declared gates cannot be changed")
                check_gates(args.gate)
                task["gates"] = args.gate  # checks, reviews, sha and attempts stay as recorded
            elif action == "submit":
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
                    # Only a command that never started is replaced by a corrected one.
                    task["checks"] = [c for c in task["checks"] if not (
                        c["suite"] == args.label and c.get("started", True) is False)]
                    entry = dict(suite=args.label, exit=None)
                    task["checks"].append(entry)
                    save(state, task)
                    try:
                        result = subprocess.run(args.argv)
                    except OSError:
                        # Kept as NotRun, so it cannot vanish and let accept pass.
                        entry["started"] = False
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
                    states = gate_states(task)
                    require(task["checks"] and all(s == "Passed" for s in states.values()),
                            "Gates not passed: " + ", ".join(f"{k}={v}" for k, v in states.items())
                            + ". Rerun an unstarted check or use rework.")
                    required = set(task["roles"]) - {"developer", "direct"}
                    require(required <= task["reviews"].keys(), "Missing review")
                    task["stage"] = "done"
                    if "gates" not in task:
                        print("Warning: legacy task without declared gates. Only the recorded checks counted.",
                              file=sys.stderr)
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
