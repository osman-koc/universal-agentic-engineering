---
name: engineering
description: Coordinate a local change using the engineering.py workflow and commit-bound evidence.
---
Use the trusted absolute CLI path supplied by the owner. Run from the target repository
root. Read AGENTS.md and inspect status before acting. For resume, reconcile the
checkpoint with Git and stop if ownership or state is ambiguous.
Run start ID SIZE RISK "criteria" after scope approval. Follow the printed roles.
Delegate implementation to uaef-developer, also for small changes. For size S with low
risk override its model with a small, inexpensive one such as haiku. Give each agent the
ticket, base or candidate SHA, scope, criteria and gates. Read the resulting diff yourself,
then integrate the candidate commit into the task branch after authorization.
Implement directly only when isolated agents are unavailable.
Use abandon REASON only when the owner drops the task or its scope or risk was wrong.
Run submit after integration, then check --label SUITE PROGRAM ARG... for each gate.
Inspect actual output. Record independent passing reviews with review ROLE SHA "evidence".
For any defect run rework and repeat from submit after fixing it. Before accept,
confirm all criteria, counts, planned gates and reviews on the same SHA. If blocked,
report the gap. Never invent an attestation. Never publish automatically.
