---
name: engineering
description: Coordinate a local change using the engineering.py workflow and commit-bound evidence.
---
Use the trusted absolute CLI path supplied by the owner. Run from the target repository
root. Read AGENTS.md and inspect status before acting. For resume, reconcile the
checkpoint with Git and stop if ownership or state is ambiguous.
A change to what people see or touch (layout, style, components, motion, interface text, web
or mobile screens) makes an interface task, also as part of a bigger one. Do not load the
guide for other work. For an interface task run design (same CLI) once before planning and
start. The project's design system and rules win. Give the full design command line to the
developer, tester and reviewer. Propose a gate for existing UI checks before start, because
gates cannot be added later. Never install third-party design skills, plugins or hooks for this.
Run start ID SIZE RISK "criteria" --gate LABEL after scope approval, declaring every required
gate (one --gate per label, proposed from the project's real checks and confirmed by the
owner). A status policy of legacy means no declared gates: tell the owner and offer
adopt --gate LABEL, never adopt without them. Follow the printed roles.
Set the command of every gate with gate --label LABEL PROGRAM ARG..., from the project's real
commands the owner confirmed. An argument {junit} becomes a fresh report path. A command may
wait until submit when its scope depends on the change. Changing one that is set needs
--reason TEXT and the owner's approval first. Put no secrets in commands.
Delegate implementation to uaef-developer, also for small changes. For size S with low
risk override its model with a small, inexpensive one such as haiku, but not when an interface
change needs visual judgement (a pure text or typo fix does not). Give each agent the
ticket, base or candidate SHA, scope, criteria and gates. Right before each dispatch read
agent_branch from status and give it as the branch name. If agent_branch is null during an active task, stop and tell the
owner. For rework pass the previous candidate SHA as the base plus the
findings. On resume inspect agent_branches and git worktree list before dispatching again.
Never delete or reset those branches without the owner. Run one writing agent at a time,
whatever the isolation level. Give each writing agent the full command line for isolation
(run inside its worktree): shared means stop. worktree and restricted are observations of
file permissions, never enforcement, so tell the owner isolation is not enforced. After
review agents finish, run status and require candidate_current true. After a developer finishes, require that HEAD,
branch and dirty of the main checkout are unchanged. Read the resulting diff yourself,
then integrate the candidate commit into the task branch after authorization.
Implement directly only when isolated agents are unavailable.
Use abandon REASON only when the owner drops the task or its scope or risk was wrong.
Run submit after integration, then check --label LABEL for each gate. Only a task with policy
gates or legacy, started by an older version, takes check --label NAME PROGRAM ARG...
Inspect actual output. Give the full review-format command line (same CLI) to the tester,
reviewer and security. Record their JSON unchanged with review ROLE SHA FILE (saved outside the
checkout, or - for standard input), also a fail: never turn a fail into a pass or a finding into
fixed or waived yourself. waived needs the owner's decision, fixed a re-check by that role. A
report that already contains waived is no approval: ask the owner about that finding before
recording it. If the owner did not decide it, send the report back to that role to set it to
open. For tracked, check that the tracking item exists. Never ask a reviewer to claim a commit they did not examine. On a task with policy gates or legacy,
review takes a plain text summary and any text counts as a pass: record only a genuine pass
there, and use rework for a fail.
For an interface task, look at the rendered result yourself at phone and desktop width
(simulator or device for native) before accept. Use a local or test build with test data and
the tools you already have. Do not install or download anything, and do not use production or a
signed-in live page for it. If that is not possible, it is "not visually verified": list the
screens to check, and accept only after the owner agrees to that.
For any defect run rework "REASON" and repeat from submit after fixing it. Before accept,
confirm all criteria, counts, planned gates and reviews on the same SHA. If blocked,
report the gap. Never invent an attestation. Never publish automatically.
