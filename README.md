![UAEF · Universal Agentic Engineering Foundation](docs/assets/banner.svg)

# Universal Agentic Engineering Foundation

UAEF helps a developer and their coding agents agree on **which commit is ready to ship**. A local Python CLI records acceptance criteria, runs checks and ties reviews to a Git commit. If the branch moves, acceptance stops.

**v6.0.0-alpha.2** · Python 3.10+ · Git · Standard library only

[Install /uae](#install-uae) · [Try it locally](#try-it-locally) · [Project setup](#project-setup) · [Review rules](#review-rules) · [Recovery](#recovery) · [Limitations](#limitations)

## Install /uae

Install once for your local Claude Code user. Run these commands in a trusted directory.
If you already have the latest toolkit checkout, run just the last command from its root.

```bash
git clone https://github.com/osman-koc/universal-agentic-engineering.git
cd universal-agentic-engineering
python3 -I install.py
```

On Windows use `python -I install.py`. Open Claude Code in a project and look for
`uae` under `/skills`. Try one of these requests:

```text
/uae
/uae start Fix the typo in the quickstart and verify the heading
/uae status
/uae resume
```

The skill is invoked explicitly. It bundles the CLI and shared rules under
`~/.claude/skills/uae/` and installs four read-only profiles in `~/.claude/agents/`.
The installer honors CLAUDE_CONFIG_DIR. No project setup or CLI path is required.
Tasks need a Git repository with a baseline commit. Each worktree keeps its own state.

Existing settings, hooks and CLAUDE.md stay untouched. A personal /uae can take
precedence over a project skill of the same name. Check for naming conflicts first.
[Claude Code skills](https://code.claude.com/docs/en/skills) · [Subagents](https://code.claude.com/docs/en/sub-agents)

Run `python3 -I install.py --uninstall` from the same version to remove matching
bundle files. Back up any pre-existing identical files first, as those also match.
The installer refuses differing files. To upgrade, uninstall with the old checkout
before installing the new version. Project checkpoints remain intact.

## How it works

![Start with scope and risk, submit a commit, run checks, collect required reviews and accept the same SHA. Rework clears previous evidence.](docs/assets/workflow.svg)

A one-line change to a button label can go straight through checks. A one-line change to a permission check needs independent testing and security review. You choose the scope and risk at the start. UAEF calculates the required roles.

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
git config user.name "UAEF Demo"
git config user.email "demo@example.invalid"
echo 'Quikstart' > guide.txt
git add guide.txt
git commit -qm "Add guide"

python3 "$CLI" start DOC-1 S low "Correct the heading to Quickstart"
echo 'Quickstart' > guide.txt
git commit -qam "Fix guide heading"
python3 "$CLI" submit
python3 "$CLI" check --label heading python3 -c \
  'from pathlib import Path; import sys; sys.exit(Path("guide.txt").read_text().strip() != "Quickstart")'
python3 "$CLI" status
python3 "$CLI" accept
```

The final line should print `DOC-1 done ['direct']`. To see the stale-commit check, repeat the demo in a fresh directory and commit another change before running `accept`.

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

Optional alternative for teams that want to commit /engineering to a repository. Skip this section when using the personal /uae skill.

From the root of a trusted Git project, run `python3 "$CLI" setup` with the absolute path to this checkout's script. Review and commit the new files before starting a task. Setup preserves existing files. Merge any missing guidance manually.

| Installed file | Purpose |
| --- | --- |
| [AGENTS.md](templates/AGENTS.md) | Approval boundaries, evidence and acceptance rules |
| [CLAUDE.md](templates/CLAUDE.md) | Imports the shared project rules |
| [.claude/skills/engineering/SKILL.md](templates/engineering/SKILL.md) | Guides the main session through the CLI |
| [.claude/agents/](templates/agents/) | Read-only developer, reviewer, tester and security profiles |

Open a fresh Claude Code session in the target project. Give it the trusted CLI path and a concrete outcome. For example:

> Use /engineering with the CLI at /absolute/path/to/engineering.py. Fix the typo in the quickstart heading. Show the diff and verify the corrected heading. Keep the change local.

The main session applies changes and runs commands. The developer profile proposes patches. Review profiles can inspect files and supplied evidence. Arrange a separate authorized environment when independent execution is required.

## Review rules

| Size | Low risk | Medium risk | High risk |
| --- | --- | --- | --- |
| S | Direct | Tester | Tester + Security |
| M | Reviewer | Tester | Tester + Security |
| L | Tester | Tester | Tester + Security |

Every route requires a clean checkout, a new candidate commit and at least one successful check. Treat authorization, payments, sensitive data and destructive migrations as high risk.

### Record evidence

Plain checks use the process exit code. For test counts, provide a fresh JUnit XML path outside the checkout or in an ignored directory. This example assumes the target project already uses pytest.

```bash
report="$(mktemp -d)/results.xml"
python3 "$CLI" check --label unit --junit "$report" python3 -m pytest --junitxml="$report"
```

The parser supports unnamespaced JUnit XML. Empty suites, skipped-only runs, errors and failures block acceptance. Inspect the selected tests yourself.

Record a review only after receiving independent evidence for that exact candidate. Use the appropriate role and a non-sensitive summary.

```bash
python3 "$CLI" review tester "$(git rev-parse HEAD)" "Replace with verified findings"
```

## Recovery

| Situation | Next step |
| --- | --- |
| Session interrupted | Run `resume` and compare the checkpoint with the branch, HEAD and working tree. |
| A check failed | Run `rework`, fix the issue, commit, then `submit` and repeat the checks and reviews. |
| Candidate changed | Use `rework` and resubmit the integrated commit. Earlier attestations are cleared. |
| Writer lock remains after a crash | Verify no CLI process is active before removing the stale lock. |

Run commands with `python3 "$CLI"` from the project root. The latest checkpoint and writer lock live under `$(git rev-parse --absolute-git-dir)/uaef/`. Starting the next task replaces the previous checkpoint. Keep long-term history in your issue tracker.

## Limitations

- **One active task per worktree.** Use one integration checkout. Scheduling, parallel writers, merges and deployments remain manual.
- **Trusted operator.** The CLI cannot authenticate reviewers, choose all required checks or verify the truth of a review summary. Keep secrets out of criteria, commands and evidence.
- **Optional hook.** [guard.py](guard.py) filters Claude Code PreToolUse events carrying agent_id or agent_type. It permits Read, Grep and Glob for those events. Unmarked calls pass through. Setup leaves hooks untouched. Test a catch-all command hook in a disposable project before use. The filter provides no filesystem confinement or OS sandbox.
- **Platform validation.** The CLI test suite covers disposable Git repositories and synthetic hook events. Live Claude Code behavior requires separate verification.

## Development

Run `python3 -m unittest -v` from the toolkit root. Tests use temporary repositories and require no credentials. Include a regression test for changes to acceptance, review or recovery behavior.

[CLI source](engineering.py) · [Tests](test_engineering.py) · [Logo](docs/assets/logo.svg) · [Report an issue](https://github.com/osman-koc/universal-agentic-engineering/issues)
