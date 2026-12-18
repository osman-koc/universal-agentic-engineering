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
