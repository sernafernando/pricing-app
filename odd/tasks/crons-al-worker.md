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
- [x] T1 (S2) closed list with gbs's data: 57 lines = 16 (PR 1) + 27 (PR 2) + 10 (PR 3) + 1 retired (P9) + 2 (#2872) + 1 Turbo off. Inline.
- [x] T2 (S3, S4, S6) engine: schedule, runs, state, retries, alerts. Inline.
- [x] T3 (S4, S6, S8) PR 1 scripts: one run at a time, honest exit code, short answers are failures. Inline.
- [x] T4 (S4) unit, memory limits, deploy restart/verify, runbook. Inline.
- [x] T5 (S3) registry of the PR 1 lines and the test against the closed list. Inline.

- [x] T6 (S8) A1: a partial ERP answer of item taxes counts as failed. Inline.
- [x] T7 (S6) `scheduled_jobs.watch` in the main worker: tells when the jobs process stops. Inline.
- [x] T8 documents collision fix, PR #2878. Repairs of old data, PR #2881 (run only with the owner's OK, after both fixes are deployed).
- [x] T9 PR 2 (S3, S4, S6), branch `feat/worker-scheduled-jobs-2` on top of PR 1: 27 lines, their scripts with one run at a time and an honest exit code. Inline. Local, menu PASS @092486a4c + `ae4b80d06`; pushed when #2885 merges.
- [x] T10 PR 3, branch `feat/worker-scheduled-jobs-3` on top of PR 2, and `fix/scheduled-sweeps` in ml-webhook. Inline. Local: 10 lines + `sweep_shipping_costs` (active publications first, oldest first, spread along the day inside ML's limits, never competing with sales) + `sync_stock_por_deposito`.

## Log
- L1 2026-12-23, original request: "The owner said YES to the crons, 'mientras no te comas ninguno'. Read the last section of /mnt/kingston/sistema/dev/handoffs/crons-al-worker-tarea.md and start: closed list first, then PR 1. Ask gbs through me."
- 2026-12-23: "menu PASS on #2872 @6cc4e83dc, offered; do not touch it. Overlap cron/worker is safe, so the 2 IVA lines go AFTER the deploy, once item_taxes.sync shows a good run."
- Design: one handler (`scheduled_jobs.run`) in `WorkerRuntime` starts each command as a child process, so heartbeat, deploy check and stop come from the runtime. A run is good only with exit code 0; 75 means another copy held the lock too long. Children get cron's environment, not the worker's.
- Shared lock: an abstract Unix socket named after the script's path (a file lock would break when a deploy replaces the script), taken by the script itself, so cron, the worker and a run by hand exclude each other whatever their user is. A waiting copy runs afterwards; none is skipped.
- 2026-12-23, owner on the old data repair: "dale." On the two new jobs: "no sé que es pero si hace falta hacelo." `sync_ageing` and `reconciliar_cc_proveedor` stay out.
- 2026-12-23: "The missing customers fix goes to pubml2 in its own PR: do not touch that logic in PR 1, only move the job."
- 2026-12-23: "From pubml2, for your engine: the worker runs in UTC; the customers service already handles it. Check every other job you move for the same (schedules and 'today' in ART)." Checked: schedules are read in Argentina time and every child gets the TZ of the cron line; a test runs a child of a UTC worker for each job.
- 2026-12-23, A1 closed by the orchestrator: gbs's logs show an empty period as ONE `Column1` row, never `[]`; the split of PR 1 stays. Added on menu's advice: `erp_rows` logs a `Column1` that is not -9, with its script.
- PR 2 findings: an ERP error in `pedidos-export/sincronizar-export-80` archived every active order until the next good run (now it stops there). The metrics roll back up to 100 (ML, TP-Link) or 500 (outside ML, Tienda Nube) good rows with each bad one, so one bad row is a failed run. A late `reprogramar_envios` works for the day of its slot.
- 2026-12-23, gbs on PR 2: 0 metrics rows with errors, but 8 runs crashed on a duplicate key of `ml_ventas_metricas` and `fuera_ml_30d` was cancelled twice by the statement timeout. Orchestrator: "two runs writing the same row at once? then the worker must not run them together". Cause: the incremental (every 5 min) and the daily (every 30) always start in the same minute, both see a new sale missing and both insert it; the read has one row per sale, so a run cannot collide with itself. Reproduced on Postgres with one run inside the other: `UniqueViolation`, the whole run lost. Fix: `single_run(group=...)`, one lock for the ML metrics scripts and one for the TP-Link ones (same pattern, no crash seen yet). Outside ML and Tienda Nube use one script each, already excluded. The commercial transactions pair was fixed in PR 1 (`insertar_si_falta`).
- `fuera_ml_30d`: its limit was the connection's 60 s per statement, not the job's 90 min. Now 5 min per statement, only inside its transactions. No day was left out: the 7-day run was good every night (47 of 47) and the 30-day one of 6/12 read again from 6/11.
- PR 2, menu's recommendation: the orders export refuses an answer where no row has IDPedido.
- PR 3: the three ml-webhook jobs run with that repo's folder and Python; their lock and exit code are in ml-webhook (its own PR, any deploy order).
- `sweep_shipping_costs`: ml-webhook cut ML's list at `--limit` before looking at the ages, so small batches always took the same publications. Fixed there: never stored first, then the oldest; stops at the first 429. Only active publications: a paused one is quoted by the items webhook when it comes back (assumption).
- `sync_stock_por_deposito`: one commit per depot. It kept a transaction open during ERP calls of up to 5 minutes, and Postgres closes one left idle for 2.
- 2026-12-23, orchestrator: "take sync_ml_publications_incremental OUT. It was decided to retire it, not fix it: it never ran since 04/11, the 03:30 full run covers that snapshot, and ~435 new ML calls an hour must not compete with sales." P9 is retired: PR 3 has 10 lines, and 55 jobs in all = 53 cron lines + 2 new. The test keeps the retired line and checks its replacement.
- 2026-12-23, orchestrator (gbs): "pxq_tiers has 1 to 5 errors of ~8,500 in 19 of 45 nights [...] a few errors = good run with the count logged as a warning; fail when nothing was processed or errors pass a sensible share (say 5%). [...] the server has NO sudo: check no runbook step uses it." PxQ: done in ml-webhook `sweep_pxq_tiers.py`, plus `stopped` when the sweep ends early, because a cut sweep also counts one single error. Runbook: `sudo` removed from every step (also the older sections); `runuser` where a step needs the worker's user.
- 2026-12-23, native review of PR 3 (base `ae4b80d06`, @ee6a88d31) and of ml-webhook (@9fa2e01), lenses resilience and reliability: both approved and acknowledged, no blocking finding. Its warnings are fixed on top: a publication ML has no cost for waits a day instead of taking a place in every batch; the catalog status fails when ml-webhook has nothing for any publication; the runbook says to deploy ml-webhook first.
- 2026-12-23, menu PASS on both branches; its recommendation: "a 429 stops the shipping-costs sweep as a good run with a warning (no retry in 5 min, no new listing); it goes on at the next hour." Done in ml-webhook (`rate_limited`), also for a 429 in the listing. RED 4 failed, then 531 passed.
