# flex-cancelled-shipping-tick
Cancelled and not delivered Flex sales count nothing, except our logistics cost when they went to the buyer's home. Branch `feat/flex-cancelled-shipping-tick`, one PR (draft + hold).
Tests: `handoffs/run_tests.sh backend|frontend <files>` on CT109; full suites in CI.

## Specs
- S1 The rule: a Flex shipment whose orders are ALL `cancelled`, not covered by ML and refunded in full, and that ML does not have as `delivered`. Anything else (delivered, partial refund, covered, a live order in the shipment, manual, other modes) stays as today.
- S2 «yo lo daría todos por cancelada»: in the rule, the Neto carries neither ML's Flex bonus nor the buyer shipping outside the payment, ticked or not, and the shipment costs 0 in Envíos Flex and in the sale.
- S3 «con la posibilidad de ponerle un tilde desde el panel de envíos que diga fueron hasta la casa del cliente la logística lo cobra igual»: ticked, Total Gauss = minus our logistics cost, with its line, and Envíos Flex counts the cost. Unknown cost = provisional, naming the missing shipping. Several orders in the shipment split it.
- S4 The tick comes set from ML's visit (`status_history.date_first_visit`) and a person can change it; NULL = nobody decided; back to ML's value = NULL again.
- S5 Column, card and Excel of Envíos Flex and the MCP tool give the same cost.
- S6 `envios_flex.config` + operator PIN, like the manual cost; every change writes `operador_actividad` with before and after. Only on shipments of the rule.
- S7 The stored numbers follow: order status / coverage, shipment delivered, ML's visit and the tick enqueue the sales of that shipment only.
- S8 One-shot script: counts by default, `--apply` enqueues only the affected sales. Formula version stays at 8. It runs in prod only with the owner's OK.
- S9 Métricas is not touched.
- S10 Help and novedad in this PR; capture of the cell.
- S11 «Put it in ONE function with its own tests per case, no copies per screen. Don't widen the PRs.» (later read by the automatic invoices and credit notes in Odoo)

## Tasks
- [x] T1 The one rule, Neto, Total Gauss (S1-S4, S9, S11) - inline
- [x] T2 Columns, triggers, migration (S4, S7) - inline
- [x] T3 Envíos Flex: cost in the three places, endpoint (S2, S3, S5, S6) - inline
- [x] T4 Script (S8) - inline
- [x] T5 Screen, help, novedad, capture (S3, S10) - inline

## Log
- L1 (30/12) Owner: «No siempre, si salió pero no se fue al domicilio del cliente no se cobra tampoco, yo lo daría todos por cancelada, pero con la posibilidad de ponerle un tilde desde el panel de envíos que diga fueron hasta la casa del cliente la logística lo cobra igual.» / «1 si hacelo, deben ser los menos casos que ocurra eso.» Orchestrator: "GO for PR 1 (the tick) ... code PR 1 on a new branch in your worktree, usual review flow."
- L2 (30/12) Orchestrator: the rule will feed automatic invoices and credit notes in Odoo: S11.
- Risk: items 1, 3 and 4 (stored money, shared resolvers, triggers): independent verifier before the review.
- L3 (30/12) For PR 2, not here: RMA stores ML's claims and returns (`rma_claims_ml`; `seriales_claims.py:471`, `/v2/claims/{id}/returns`): check them before guessing units from the amount. Having no RMA is NOT enough to call a product lost.
- L4 (30/12) Independent verifier: S1-S11 PASS, no blockers; 1201 existing tests and the new ones green. Two screen details fixed with a RED test each (cost edited by hand then ticked again; dead tap on the phone). Advisory, from before: the payments trigger does not watch `transaction_amount`.
- L5 (30/12) Native review approved (risk, resilience, reliability), 5 advisories. Fixed here: a page looks up only its own shipments, the tooltip changes with the tick, a test that the MCP hides `costo_si_se_cobra`. Not real: unknown ids are filtered above in `compute.py`; an order that joins the shipment is enqueued by the trigger that was there.
- L6 (30/12) For PR 2: "ML gave us the money" = the payment's `status_detail` `bpp_covered`, waiting for Mercado Pago's movements.
- L7 (30/12) CI red: the tick's trigger used `order_metrics_enqueue_etiquetas_envio()`, a function of another migration, so that one could not go down on its own. It has its own function now. The real downgrade was right before too (this migration goes down first); a test pins that no trigger borrows a function.
