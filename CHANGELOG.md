## 6.0.0-alpha.11
- Breaking: every gate has one locked command. After `start`, set it with `gate --label LABEL PROGRAM ARG...`. `submit` refuses gates without one, and `check --label LABEL` runs exactly the stored command. Changing it needs `--reason TEXT`: the old command, its results and the reason stay in the record, `accept` prints them, and the gate must run again. A failed or interrupted gate cannot be changed before `rework`. Every new check records its arguments.
- An argument `{junit}` becomes a fresh JUnit report path outside the checkout, read and removed after the run.
- Breaking: `review` takes a JSON record (a file, or - for standard input) instead of free text. It is validated and tied to the commit that was really examined. A fail verdict or an open finding above info blocks `accept`, which also prints findings marked waived or tracked and earlier failures on the same content. The new read-only `review-format` command prints the format with an example. The tester, reviewer and security profiles end their report with it. No frontmatter changed.
- `start` keeps the finished task as `done-TICKET-TIME.json`, and `rework` takes an optional reason.
- A ticket of more than about 220 characters no longer blocks `abandon`. A closed terminal (SIGHUP) no longer leaves the writer lock behind, neither in a project nor during an install or update. Untrusted text in error messages is escaped and cut.
- Checkpoint format 3: older versions cannot continue an unfinished task started by this version until you update again (alpha.4 to alpha.6 can only abandon it). Finished tasks do not block alpha.4 to alpha.10, but their next `start` replaces the finished checkpoint. Tasks started by an older version finish under their old rules.
- The display name is now Universal Agentic Engineering, UAE for short. Technical names keep the prefix `uaef`.
- The project has an MIT licence.

## 6.0.0-alpha.10
- New read-only `design` command: one shared interface guide, written in our own words from ideas in three public skill repositories (see docs/design-sources.md). No third-party code is included. It works outside a Git repository and creates no state.
- /ua, /engineering and the developer, tester and reviewer profiles use it for tasks that change what people see or touch. The project's own design system wins, and the main session checks the rendered result in a local or test build, or reports it as not visually verified and accepts only after the owner agrees. It is guidance, not enforcement.
- The guide ships inside engineering.py, not as a new file, because installed updaters accept only the fixed list of bundled files. No frontmatter changed.

## 6.0.0-alpha.9
- The developer, tester, reviewer and security profiles set `effort` explicitly (medium for developer and tester, high for reviewer and security), so it no longer depends on the environment default. `CLAUDE_CODE_EFFORT_LEVEL` still overrides it. The update preview shows the new effort lines as PERMISSIONS CHANGE; this is a frontmatter change, not a permission grant.
- README: the agent roles table has an Effort column, and a short note explains the setting and the Sonnet 5.6 and Claude Code 2.1.354 requirement.
- /ua stays on for the rest of the chat: later messages need no prefix until `/ua stop` or a new chat. It is an instruction in the skill, not enforcement, and nothing is saved. The new `stop` command keeps an active task. The update preview shows the changed `argument-hint` as PERMISSIONS CHANGE; this is not a permission grant.

## 6.0.0-alpha.8
- A checkpoint with a wrong-shaped field (every field the commands read: unknown stage, bad gate list, ticket with other characters, bad `sha`, `checks` or `reviews`, or one missing in review and done) is now refused as damaged by every command, status included, and left untouched. Before, it loaded and failed later with a traceback. Every checkpoint written by alpha.3 to alpha.7 still loads.
- The update token also binds a random install ID (`ua-state/install-id`), replaced on every install, update, rollback and uninstall attempt after validation passes and before any other file changes. After the update from alpha.7 the ID exists only from the first change made by alpha.8, and until then the modification time guards. An unreadable ID file stops the command with a message to remove it and preview again. An older token can no longer match again after an update and rollback on a filesystem with coarse timestamps. If an older updater runs in between, it does not replace the ID, so only the modification time of `current.json` guards that step. Uninstall removes the file. The preview never writes it.

## 6.0.0-alpha.7
- Breaking: a task with declared gates is saved in a wrapper (`format` 2) that older versions (alpha.3 to alpha.6) refuse to act on. They leave it untouched, so they can no longer accept it without its gates. A finished task is stored as plain done, so older versions may start the next one. A wrapper with an unknown format makes every command, including status, stop with a message to update /ua. Update /ua again or abandon the task to continue.
- Breaking: update and rollback print `--confirm VERSION@TOKEN`. The token binds the command, the previewed bundle, the installed bundle and its install time. A plain version, a changed asset, a changed baseline or a token used before is refused with "Not the previewed change. Preview again." The preview now also blocks on local changes. Updating from alpha.6 itself still confirms by version only, because the old updater runs.
- status and resume print `policy` (`gates`, `legacy` or null). accept of a legacy task warns on stderr. New `adopt --gate LABEL` gives an active or review task without gates declared gates and keeps all its evidence.
- Checkpoints are validated strictly: damaged or unknown files stop every command untouched, an interrupted abandon must be finished with abandon, and version tags accept ASCII digits only.
- Rollback preview warns when the older version has a lower checkpoint format.
- Isolation level `confined` is now `restricted`, and the report has `enforcement: unverified`. It is a diagnostic, never an authorization: one writing agent at a time at every level.

## 6.0.0-alpha.6
- `/ua TASK` is the main form. `start` is optional. Command words count only when they are the whole request, so a task may begin with one.

## 6.0.0-alpha.5
- Breaking: start now needs at least one `--gate LABEL`. Declare every required check up front. Checkpoint format 1 stays, and older checkpoints without gates keep working under the old rule.
- A check whose program cannot start stays recorded as not run and blocks accept. It no longer disappears. A later check with the same label replaces only such unstarted entries, so a mistyped command needs no rework. A failed or interrupted check still needs rework.
- accept requires every recorded check and every declared gate to pass. status and resume show gates as Passed, Failed or NotRun.
- status and resume show agent_branch (the next unused uaef/TICKET-N) and agent_branches. start rejects tickets that cannot form a branch name. Agent profiles use the supplied branch, never reset or overwrite one and stop when it exists.
- New read-only isolation command reports whether a process can write outside its worktree (shared, worktree or confined). It is a passive permission check, not enforcement.
- Update and rollback previews download and validate the target bundle and list frontmatter changes except description (tools added and removed, other keys as removed and added lines), plus other changed files. The same disclosure is printed again on the confirmed run. It fails closed: frontmatter that is not plain `key: value` lines (empty or null tools, duplicate keys, quoted tools, continuation lines, CRLF, BOM, control characters) always prints PERMISSIONS CHANGE with the full new frontmatter. Remote text is printed with control characters escaped.
- The preview does not pin the asset. A replaced asset is disclosed again on the confirmed run, but the run is not stopped.
- agent_branches no longer lists branches of another ticket such as uaef/T-1-1 for ticket T.

## 6.0.0-alpha.4
- Developer and tester profiles write and run tests in their own worktree. Reviewer and security inspect with Bash and have no edit tools.
- Small low-risk changes go to the developer profile on a small model instead of the main session.
- Add abandon. Keep rejected evidence under attempts after rework.
- Read status while a check runs and on a detached HEAD. Release locks on termination.
- Ignore agent worktrees in the clean checkout test. Accept -- before a check command. A command that cannot start no longer blocks the candidate.
- Restore the previous bundle when an update is interrupted.
- Remove guard.py, which denied the tools these profiles need.

## 6.0.0-alpha.3
- Rename the personal skill to /ua and migrate stock alpha.2 installations.
- Add version, changelog, daily checks, stable and beta channels, confirmed updates and local rollback.
- Keep checkpoint format 1 compatible with alpha.2.

## 6.0.0-alpha.2
- Add personal Claude Code installation.

## 6.0.0-alpha.1
- Introduce local Git workflow and review gates.
