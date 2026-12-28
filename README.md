![UAE · Universal Agentic Engineering](docs/assets/banner.svg)

# Universal Agentic Engineering

Universal Agentic Engineering (UAE for short) helps a developer and their coding agents agree on **which commit is ready to ship**. A local Python CLI records acceptance criteria, runs checks and ties reviews to a Git commit. If the branch moves, acceptance stops.

**v6.0.0-alpha.11** · Python 3.10+ · Git · Standard library only

[Install /ua](#install-ua) · [Try it locally](#try-it-locally) · [Project setup](#project-setup) · [Review rules](#review-rules) · [Interface work](#interface-work) · [Recovery](#recovery) · [Limitations](#limitations) · [Roadmap](#roadmap)

## Install /ua

Install once for your local Claude Code user. Run these commands in a trusted directory.
If you already have the latest toolkit checkout, run just the last command from its root.

```bash
git clone https://github.com/osman-koc/universal-agentic-engineering.git
cd universal-agentic-engineering
python3 -I install.py
```

On Windows use `python -I install.py`. Open Claude Code in a project and look for
`ua` under `/skills`. Try one of these requests:

```text
/ua
/ua Fix the typo in the quickstart and verify the heading
/ua status
/ua resume
/ua stop
```

Write the task right after `/ua`. Words such as `status` or `update` are commands only when
they stand alone, so `/ua update the login page` is a task. `/ua start TASK` still works.

After a task, `status`, `resume` or a bare `/ua`, the mode stays on for that chat: your later
messages are handled under /ua without the prefix, until you type `/ua stop` or open a new
chat. Maintenance commands still need the prefix. The mode grants no approval, and
`/ua stop` leaves an active task in place for `/ua resume`. This is an instruction the model
follows, not enforcement. If it loses track in a very long chat, type `/ua` again.

The skill is invoked explicitly. It bundles the CLI and shared rules under
`~/.claude/skills/ua/` and installs four agent profiles in `~/.claude/agents/`.
The installer honors CLAUDE_CONFIG_DIR. No project setup or CLI path is required.
Tasks need a Git repository with a baseline commit. Each worktree keeps its own state.

Existing settings, hooks and CLAUDE.md stay untouched. A personal /ua can take
precedence over a project skill of the same name. Check for naming conflicts first.
[Claude Code skills](https://code.claude.com/docs/en/skills) · [Subagents](https://code.claude.com/docs/en/sub-agents)

## Updates and rollback

**Coming from alpha.2?** Run `git pull --ff-only` in a clean toolkit checkout
(or clone again), then `python3 -I install.py` once. Stock /uae files migrate
to /ua. Changed files block the migration. Back up customizations before reconciling.
Restart Claude Code. No project checkout or checkpoint needs rewriting.

| Command | Behavior |
| --- | --- |
| `/ua version` | Show installed version and channel |
| `/ua channel beta` | Include alpha, beta, RC and stable builds |
| `/ua channel stable` | Follow stable releases only (default, no automatic downgrade) |
| `/ua check-update` | Query public GitHub Releases immediately |
| `/ua update` | Preview the upgrade and ask for confirmation |
| `/ua rollback` | Preview restoration of the previous local bundle |
| `/ua changelog` | Read installed release notes |

The original clone can be deleted. The personal skill requests a check on normal
invocations, throttled to once per 24 hours per channel. Set `UA_NO_UPDATE_CHECK=1`
to disable background queries. GitHub receives a public release API request with
no project contents. Offline checks are best effort. Alpha users should choose
beta to follow prereleases. The project-only /engineering workflow stays separate.

For manual operation outside Claude Code, run the installed script:

```bash
UPDATER="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/ua/update.py"
python3 -I "$UPDATER" version
python3 -I "$UPDATER" update
# After reviewing the target, paste the exact value the preview printed.
python3 -I "$UPDATER" update --confirm X.Y.Z@TOKEN
```

Close other sessions during changes. The preview prints one line, `--confirm VERSION@TOKEN`.
TOKEN is the first 32 hex characters of a SHA-256 over the command, the exact target bundle,
the installed bundle, the modification time of `current.json` and the install ID. The install ID
is a random value in `ua-state/install-id`. Every install, update, rollback and uninstall attempt
replaces it after validation passes and before any other file changes. A preview never writes it. The confirmed run
recomputes the token from what it just downloaded or read and installs that same object. A replaced
asset, a different installed baseline, the other command, a plain version, or a token from before an
install or rollback stops with "Not the previewed change.
Preview again." and changes nothing. The token proves that the change is the previewed one, not that the owner approved it. No approval is stored. The install ID is not a secret. Local changes to installed files
block both the preview and the confirmed run. The updater checks the GitHub asset SHA-256,
fixed file list, bundle format and local files before replacement. Integrity comes
from the digest GitHub reports for the release asset, not from an independent signature.
It trusts the repository and GitHub API. There is no signing key. Bundle state
and one previous version live in `~/.claude/ua-state/`. Rollback covers managed
files only and swaps the two versions. The bundle `checkpoint` key (format 1) stays in place and project checkpoints are not rewritten.
Other bundle formats require manual migration. File replacement is atomic per file,
not across the bundle. After a hard interruption preserve ua-state and inspect
the files before clearing a stale writer.lock. Reopen Claude Code after changes.

To uninstall, run `python3 -I install.py --uninstall` from a toolkit checkout.
This also removes the local rollback copy and the install ID. It preserves project checkpoints.

### Publishing

Update VERSION and CHANGELOG.md. On master the Tests workflow publishes ua.json
through GitHub Releases after the test matrix succeeds. Prereleases use
`X.Y.Z-alpha.N`, `X.Y.Z-beta.N` or `X.Y.Z-rc.N`. Existing releases are skipped.
A maintainer can also run the workflow manually on master.

### Permission changes in updates

`update` and `rollback` previews download the target bundle, check its GitHub digest and
print what changes before the "Preview only" line. For each agent profile and the skill
they list frontmatter changes except `description`: added and removed tools for the `tools`
key, and removed and added lines for any other key (model, isolation, hooks, permissionMode,
mcpServers, allowed-tools, including multi-line values), then the other changed files.
A rollback to a version with a lower checkpoint format also prints that unfinished tasks saved
by this version stay locked in the older version until you update again and are kept untouched.
A finished task does not block the older version, but its next `start` replaces the finished
checkpoint: copy `uaef/checkpoint.json` from the Git directory first if you need it.
When tools are added or other frontmatter changes, a `PERMISSIONS CHANGE` line asks you to
review before confirming. A profile without a `tools` key inherits every tool, so removing
the key widens access. The confirmed run prints the same disclosure again, and now also
refuses to install anything but the previewed change.

The comparison fails closed. It only trusts plain frontmatter: `---` lines around
`key: value` lines with unique keys, non-empty printable values that do not contain `---`, no YAML anchors, tags or
block scalars, quoted values only outside `tools`, and `tools` as a comma-separated list of
plain names. For anything else (empty, `[]` or null tools, duplicate keys, continuation
lines, CRLF line ends, a BOM, control characters, in the old or the new file) the preview
always prints `PERMISSIONS CHANGE`, says the frontmatter cannot be compared reliably and
prints the whole new frontmatter. The update is not refused, because a later version may
legitimately use hooks. Text taken from a bundle is printed with control and bidi characters
escaped. The shipped files are plain.

## How it works

![Start with scope and risk, submit a commit, run checks, collect required reviews and accept the same SHA. Rework clears previous evidence.](docs/assets/workflow.svg)

A one-line change to a button label can go straight through checks. A one-line change to a permission check needs independent testing and security review. You choose the scope and risk at the start. UAE calculates the required roles.

## Try it locally

This Bash example creates a disposable repository. It uses a local Git identity for the demo and leaves your global settings untouched. The CLI works without Claude Code.

```bash
git clone https://github.com/osman-koc/universal-agentic-engineering.git
cd universal-agentic-engineering
python3 -m unittest -v
CLI="$PWD/engineering.py"

demo="$(mktemp -d)"
cd "$demo"
git init -q
git config user.name "UAE Demo"
git config user.email "demo@example.invalid"
echo 'Quikstart' > guide.txt
git add guide.txt
git commit -qm "Add guide"

python3 "$CLI" start DOC-1 S low "Correct the heading to Quickstart" --gate heading
python3 "$CLI" gate --label heading python3 -c \
  'from pathlib import Path; import sys; sys.exit(Path("guide.txt").read_text().strip() != "Quickstart")'
echo 'Quickstart' > guide.txt
git commit -qam "Fix guide heading"
python3 "$CLI" submit
python3 "$CLI" check --label heading
python3 "$CLI" status
python3 "$CLI" accept
```

The final line should print `DOC-1 done ['developer']`. To see the stale-commit check, repeat the demo in a fresh directory and commit another change before running `accept`.

<details>
<summary>PowerShell setup for an existing project</summary>

From the toolkit checkout, save the script path and switch to your target repository root. Replace the example path first.

```powershell
$CLI = (Resolve-Path .\engineering.py).Path
Set-Location C:\projects\your-project
python $CLI setup
git status --short
```

</details>

## Project setup

Optional alternative for teams that want to commit /engineering to a repository. Skip this section when using the personal /ua skill.

From the root of a trusted Git project, run `python3 "$CLI" setup` with the absolute path to this checkout's script. Review and commit the new files before starting a task. Setup preserves existing files. Merge any missing guidance manually.

| Installed file | Purpose |
| --- | --- |
| [AGENTS.md](templates/AGENTS.md) | Approval boundaries, evidence and acceptance rules |
| [CLAUDE.md](templates/CLAUDE.md) | Imports the shared project rules |
| [.claude/skills/engineering/SKILL.md](templates/engineering/SKILL.md) | Guides the main session through the CLI |
| [.claude/agents/](templates/agents/) | Developer, tester, reviewer and security profiles |

Open a fresh Claude Code session in the target project. Give it the trusted CLI path and a concrete outcome. For example:

> Use /engineering with the CLI at /absolute/path/to/engineering.py. Fix the typo in the quickstart heading. Show the diff and verify the corrected heading. Keep the change local.

### Agent roles

The main session plans, integrates and accepts. Each agent works in its own Git worktree. The technical names of agents, branches and the state directory keep the older prefix `uaef`, so that existing installs can update.

| Profile | Model | Effort | Access |
| --- | --- | --- | --- |
| Developer | Sonnet, or a small model such as Haiku for S + low without visual judgement | medium | Writes and tests on its own branch |
| Tester | Sonnet | medium | Runs the candidate, writes test code only |
| Reviewer, Security | Sonnet | high | Inspects and scans, has no edit tools |

The reviewer and security roles are read-only by instruction plus missing edit tools. They have Bash, so this is not enforcement. Only one writing agent runs at a time, whatever the isolation level.

The profiles set `effort` explicitly, so it does not depend on the environment default. It stays the same when the developer runs on a smaller model. The environment variable `CLAUDE_CODE_EFFORT_LEVEL` overrides it. `sonnet` is an alias for the current Sonnet, which on the Anthropic API is Sonnet 5.6 at the time of writing. Sonnet 5.6 and Opus 5.6 need Claude Code 2.1.354 or later (`claude update`). See [model configuration](https://code.claude.com/docs/en/model-config).

### Branches and isolation

`status` and `resume` print `agent_branch`, the next unused `uaef/TICKET-N` for the active task (existing branches, `-tests` or suffixed variants and refs of that exact name count as used), and `agent_branches`, the existing `uaef/TICKET-N` and `uaef/TICKET-N-SUFFIX` branches with their SHA (a suffix cannot start with a digit, so ticket T does not list branches of ticket T-1). The main session passes that name to the agent. Agents stop when it exists, and nothing resets, overwrites or deletes a branch. For rework the previous candidate SHA is the base. Names are compared ignoring case, because some file systems do. If `agent_branch` is null while a task is active, a branch named exactly `uaef` blocks every `uaef/...` name: rename it. `agent_branches` lists exact-case names only.

`isolation` needs Git 2.31 or newer (`rev-parse --path-format`). `python3 "$CLI" isolation`
is a read-only command an agent runs inside its own worktree. It prints JSON with `worktree`,
`main_checkout`, `level`, `enforcement` (always `unverified`) and `writable_outside`. It never writes: it asks the operating
system with `os.access` whether the current process can write the main checkout, the common
Git `hooks` directory and `config`, the directory holding this script, and the regular files
directly inside the main checkout root and inside `hooks` (one level, no recursion, so a
writable file in a locked directory counts; `writable_outside` lists the first writable
file per directory). `shared` means the process is in the main checkout. `restricted` means
none of those paths is writable. Otherwise `worktree`, which is also the answer when it
cannot tell (for example a repository without a standard `.git` directory, or a directory
that cannot be listed). It is a passive check of OS-level permission as seen by the process.
`restricted` covers only the listed paths. It says nothing about reads, the network, other
agents' worktrees or the rest of the filesystem. It is a diagnostic, never an authorization:
`shared` means stop, and every other level still means one writing agent at a time.

Three things are different: separate worktrees (where files live), observed permissions (what
this tool reads from the operating system) and verified OS enforcement (a sandbox that was
shown to hold). This tool only observes. Native Claude Code sandboxing (`sandbox.enabled`,
`sandbox.failIfUnavailable`, `sandbox.allowUnsandboxedCommands` set to false; macOS, Linux and
WSL2, not native Windows) applies to the whole session and is the owner's setting, not
something UAE checks or changes.

Claude Code starts agent worktrees from the remote default branch unless `worktree.baseRef` is `head`. The profiles therefore switch to the supplied commit first. Ignored files such as dependencies and local settings are missing in a new worktree.

## Review rules

| Size | Low risk | Medium risk | High risk |
| --- | --- | --- | --- |
| S | Developer only | Tester | Tester + Security |
| M | Reviewer | Tester | Tester + Security |
| L | Tester | Tester | Tester + Security |

Every route requires a clean checkout, a new candidate commit and a passing check for every gate declared at start with `--gate LABEL` (repeatable, blank and duplicate labels are rejected). Accept also needs every recorded check to pass. A check whose program cannot start stays recorded as `NotRun` and blocks accept. Re-running `check` with the same label replaces only such unstarted entries. A failed or interrupted check needs `rework`. There is no command to remove or waive a gate: `abandon` and start again. `status` shows each gate as `Passed`, `Failed` or `NotRun`. `status` and `resume` print `policy`: `commands` (gates with locked commands), `gates` (declared gates only, saved by alpha.5 to alpha.10), `legacy` (none declared, at least one check and all passing, and `accept` warns on stderr) or null (no task). Tasks started by an older version finish under their own rules. `adopt --gate LABEL [--gate ...]` gives an active or review task of the current branch declared gates. It keeps checks, reviews, sha and attempts, shows missing gates as `NotRun` and is refused when gates already exist. The owner chooses the labels. Treat authorization, payments, sensitive data and destructive migrations as high risk.

Each gate has one locked command, set with `gate --label LABEL PROGRAM ARG...` before `submit`. It is stored as an argument list and never goes through a shell. `check --label LABEL` runs exactly that command and refuses another one. Changing it needs `gate --label LABEL --reason TEXT PROGRAM ARG...`. The old command, the new one and the reason stay in the record, `accept` prints them, and in review the gate is `NotRun` again. A gate that failed or was interrupted cannot be changed before `rework`.

### Record evidence

Plain checks use the process exit code. For test counts, write `{junit}` where the command takes a JUnit XML path. Each run gets a fresh path outside the checkout, and the report is removed after it was read. This example assumes the target project already uses pytest.

```bash
python3 "$CLI" gate --label unit python3 -m pytest "--junitxml={junit}"
python3 "$CLI" check --label unit   # after submit
```

`check --junit PATH` uses and keeps a new report at that path instead. Extra checks with an undeclared label take their command directly (`check --label NAME PROGRAM ARG...`) and must pass too. The parser supports unnamespaced JUnit XML. Empty suites, skipped-only runs, errors and failures block acceptance. Inspect the selected tests yourself.

A review is a JSON record written by the role that did it: verdict, the commit it really examined, what was checked, files, commands with exit codes, findings and, for the tester, how the tests were shown to fail without the change. `python3 "$CLI" review-format` prints the format with an example. Record it unchanged, from a file outside the checkout or from standard input.

```bash
python3 "$CLI" review tester "$(git rev-parse HEAD)" /path/outside/the/checkout/review.json
```

Incomplete records, files that are in none of the candidate, the examined commit and the task base, and impossible line numbers are refused. Every record is kept and the last one of a role counts. `accept` stops on a missing review, a `fail` verdict or an open finding above `info`. When the reviewed commit is not the candidate, the CLI lists the files that differ and the record must say what of that was examined. `accept` prints such reviews, findings marked waived or tracked (the CLI cannot verify the decision or the item), and failed checks and reviews on the same content that were replaced or belong to an earlier attempt. Tasks started by an older version still take a plain text summary.

## Interface work

A task that changes what people see or touch (layout, style, components, motion, interface text,
web or mobile screens) is an interface task, also when that is only part of a bigger task. /ua and
/engineering then use one shared guide, printed by `python3 "$CLI" design`. It works outside a Git
repository and creates no state. Backend and CLI work does not load it.

The project's own design system and rules win over the guide. Before accepting, the main session
looks at the rendered result at phone and desktop width (simulator or device for native), using
a local or test build with test data and installing nothing. If that is not possible, it reports
"not visually verified", lists the screens to check and accepts only after the owner agrees.

The guide is written in our own words from ideas in three public skill repositories. See the
[credits and review notes](docs/design-sources.md). It is guidance, not enforcement, and the agent
profiles have no browser tools.

## Recovery

| Situation | Next step |
| --- | --- |
| Session interrupted | Run `resume` and compare the checkpoint with the branch, HEAD and working tree. |
| A check failed or was interrupted | Run `rework "reason"`, fix the issue, commit, then `submit` and repeat the checks and reviews. |
| A check could not start (typo) | Run `check` again with the same label and the corrected command. No rework needed. A locked gate needs `gate --label LABEL --reason TEXT PROGRAM ARG...` first. |
| A locked command is wrong | The same `gate` command with a reason. After a failed or interrupted check run `rework` first. |
| A branch or stale agent worktree exists | Use the `agent_branch` name from `status`. Inspect `agent_branches` and `git worktree list`. Never delete or reset them without the owner. |
| Candidate changed | Use `rework` and resubmit the integrated commit. Earlier evidence and the optional reason stay listed under `attempts` and no longer count. |
| Wrong scope or risk, or task dropped | Run `abandon "reason"`, then `start` again. The old record moves to `abandoned-TICKET-TIME.json`. |
| An older version says "Missing task or wrong branch" | An unfinished task saved by a newer version is locked against alpha.3 to alpha.6 on purpose. Update `/ua` again, or `abandon` it (alpha.3 has no abandon command, so update instead; evidence moves to `abandoned-TICKET-TIME.json`). |
| Any command says "Checkpoint format 3 is not supported" | alpha.7 to alpha.10 refuse an unfinished task saved by alpha.11 or newer and leave it untouched. Update `/ua` again to finish or abandon it. A finished task does not block them, but their next `start` replaces its checkpoint. |
| Any command says the checkpoint is damaged | The file is truncated, empty, has a wrong-shaped field (any field the commands read, such as an unknown stage or a bad gate list) or is not a valid checkpoint. It was left untouched. Inspect it, or move it aside yourself. |
| `Abandon was interrupted. Run abandon again.` | A crash hit during `abandon`. Run `abandon "reason"` again. The first reason is kept. |
| `status` shows `policy: legacy` | The task predates gates. Only recorded checks count. Ask the owner for labels and run `adopt --gate LABEL`, or finish it as is. |
| The updater says it cannot use `ua-state/install-id` | The file is not a regular file or unreadable. Nothing was changed. Remove it and preview again. |
| Writer lock remains after a crash | The message names the process ID. Verify it is gone before removing the lock. |

Run commands with `python3 "$CLI"` from the project root. The latest checkpoint and writer lock live under `$(git rev-parse --absolute-git-dir)/uaef/`. Starting the next task moves the finished checkpoint to `done-TICKET-TIME.json` in the same directory (the names keep the first 100 characters of a long ticket). If a crash hits in between, run `start` again. Keep long-term history in your issue tracker.

## Limitations

- **One active task per worktree.** Use one integration checkout. The CLI does not schedule agents, merge or deploy.
- **Trusted operator.** The CLI cannot authenticate reviewers, choose all required checks or verify the truth of a review. The record format proves completeness, not truth. Keep secrets out of criteria, commands and evidence.
- **Gates are declared by the operator.** The CLI enforces that declared gates passed on the current commit with their locked commands. It cannot know that they are sufficient. A locked command does not stop anyone from weakening the script it calls or from choosing a weak command at the start.
- **Commands are stored in the checkpoint.** Never put a secret in one. Read it from the environment inside the script. One typed by mistake stays in the record (amendments, `done-` and `abandoned-` files), and `status` and `accept` print it: rotate it.
- **The checkpoint is trusted.** It is a local file that can be edited by hand.
- **Windows runs programs differently.** `.cmd` and `.bat` programs go through cmd.exe although the CLI uses no shell. A bare program name, git included, may be found in the current directory. Run the CLI only in checkouts whose candidate you are ready to execute.
- **Unfinished tasks need this version.** alpha.7 to alpha.10 refuse them, and alpha.3 to alpha.6 cannot act on them (alpha.4 to alpha.6 can still abandon them). Tasks saved by alpha.5 or alpha.6 and not yet touched by alpha.7 are still flat and are not protected against alpha.3 or alpha.4.
- **Confirmation binds to bytes, not to a publisher.** Authenticity needs attestations (Roadmap). An update from alpha.6 itself still confirms by version only, because the old updater runs. Token freshness comes from the install ID. Only an older updater, which does not replace it, still relies on the modification time of `current.json` alone. After the update from alpha.7 the ID exists only from the first change made by alpha.8, and until then the modification time guards.
- **Read-only roles are not enforced.** Reviewer and security have Bash. Their read-only role is an instruction plus missing edit tools.
- **The interface guide is guidance, not enforcement.** The CLI does not check that it was applied or that anyone saw the result. The agent profiles have no browser tools, so the rendered check is the main session's job.
- **Worktrees are not a sandbox.** Claude Code keeps file tools inside an agent's worktree, but a shell command can still write elsewhere. Use native Claude Code sandboxing or your own PreToolUse hook when agents must be confined. Setup leaves hooks untouched. This is not verified by the CLI tests.
- **Command-rewriting hooks.** In auto mode, a hook that rewrites a shell command can leave the call without a permission verdict. The agent profiles treat that as a refusal, stop and report it. Try your hook setup in a disposable repository first.
- **Platform validation.** The CLI test suite covers disposable Git repositories. Live Claude Code behavior requires separate verification.

## Roadmap

- Parallel writing agents, only under verified OS enforcement (not observed permissions), and adaptive parallel orchestration after that.
- Release attestations as an independent integrity check of who published a release, beyond the GitHub digest.

## Development

Run `python3 -m unittest -v` from the toolkit root. Tests use temporary repositories and require no credentials. Include a regression test for changes to acceptance, review or recovery behavior.

[CLI source](engineering.py) · [Tests](test_engineering.py) · [Logo](docs/assets/logo.svg) · [Report an issue](https://github.com/osman-koc/universal-agentic-engineering/issues)

## License

[MIT](LICENSE), Copyright (c) 2026 Osman Koc.
