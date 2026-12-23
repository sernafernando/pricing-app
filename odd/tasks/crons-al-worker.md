# Scheduled jobs in our worker (crons-al-worker)
Branch: `feat/worker-scheduled-jobs` (PR 1; its base commits are #2872). Delivery: 3 PRs, draft + hold, base main. Tests: CT109 runner, only touched files; CI for the rest.
A third process, `pricing-worker-jobs`, runs today's cron commands as they are.

## Specs
- S1 (owner, verbatim): "sí, mientras no te comas ninguno."
- S2: "A closed list, line by line": every active line of every scheduler of the server, numbered, with its destination: "PR 1/2/3, #2872, already in a worker handler (which one, and the proof it does ALL the same work), or switched off by the owner (only Turbo). Nothing "to be seen later"." "gbs gives the server's real list; the repo's copy is not proof."
- S3: "Same command, arguments, schedule (ART) and environment as today for each. A test compares the registry with that list: a missing or changed one fails the CI."
- S4: "A line leaves cron only when its replacement has already RUN well in prod, seen by gbs with the same result, one by one, with backup. If the two cannot coexist for a moment, a shared lock, never a gap. The owner deploys alone: nothing may depend on a manual step right before ./deploy.sh."
- S5: ""Retired" or "already covered" (sync_ml_publications_*, drain_promo_refresh) also need that proof before their line goes; meanwhile they stay as they are."
- S6: "A job that fails or stops running must be SEEN: say where, and who is told."
- S7: "After each PR gbs re-counts: lines before = still in cron + moved + switched off by the owner."
- S8 (orchestrator, after the review of #2872): "use that same pattern for every job, correct the runbook ('right before ./deploy.sh' is wrong), and A1 (a partial GBP answer must not show green)."

## Tasks
- [ ] T1 (S2) closed list with gbs's data. Inline. Waiting for gbs.
- [ ] T2 (S3, S4, S6) engine: schedule, runs, state, retries, alerts. Inline.
- [ ] T3 (S4, S6, S8) PR 1 scripts: one run at a time, honest exit code, short answers are failures. Inline.
- [ ] T4 (S4) unit, memory limits, deploy restart/verify, runbook. Inline.
- [ ] T5 (S3) registry of the PR 1 lines and the test against the closed list. Inline; needs T1.

## Log
- L1 2026-12-23, original request: "The owner said YES to the crons, 'mientras no te comas ninguno'. Read the last section of /mnt/kingston/sistema/dev/handoffs/crons-al-worker-tarea.md and start: closed list first, then PR 1. Ask gbs through me."
- 2026-12-23: "menu PASS on #2872 @6cc4e83dc, offered; do not touch it. Overlap cron/worker is safe, so the 2 IVA lines go AFTER the deploy, once item_taxes.sync shows a good run."
- Design: one handler (`scheduled_jobs.run`) in `WorkerRuntime` starts each command as a child process, so heartbeat, deploy check and stop come from the runtime. A run is good only with exit code 0; 75 means another copy held the lock too long. Children get cron's environment, not the worker's.
- Shared lock: `flock` on the script's own source file (read-only open), taken by the script itself, so cron, the worker and a run by hand exclude each other whatever their user is. A waiting copy runs afterwards; none is skipped.
