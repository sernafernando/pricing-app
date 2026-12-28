# ventas-fuera-costo-envio
Count the real shipping cost of a venta por fuera whose document charges none, in its own row. Branch `feat/ventas-fuera-costo-envio`, one PR (draft + hold).
Tests: `handoffs/run_tests.sh backend|frontend <files>` on CT109; full suites in CI.

## Specs
- S1 Tie, sure: «mismo número de pedido». Invoice `ct_soh_id` + `ct_soh_bra_id` = label `manual_soh_id` + `manual_bra_id`; not when the label names another customer. Tied alone.
- S2 Tie, probable: only the customer, near date, one invoice and one shipment: «the 3 probable ones to a list to confirm». A person accepts or rejects; never guessed; a rejection is remembered.
- S3 «from 01/10/2026, REAL costs only, no estimates for these». A tied shipment without a real cost adds nothing.
- S4 Own row «Gastos de envío»: price 0, 0 units, the cost as is (no Costo D). «products' markup unchanged».
- S5 One number: list, its totals, the document and Métricas canal fuera / todo read the same row.
- S6 Never twice: a document that charges shipping (item 460 / 2953, or a line named envío) gets no row. «Not included: documents WITH shipping item that use an estimate today: they stay as they are.»
- S7 «a credit note keeps the cost»: it stays on the invoice, the credit note adds nothing.
- S13 «after a credit note + a new invoice of the same order, the shipment must MOVE to the new invoice, not count on both nor stay on the cancelled one.»
- S8 One shipment for several sales is split by amount, to the cent; several shipments for one sale are added; a cancelled shipment takes its cost away.
- S9 «ML untouched».
- S10 Migration: one new empty table, next free number (shared with piconf). «Filling the past: script, dry run first; gbs runs it after the deploy, backup before.»
- S11 RMA and supplier pick-ups are never a sale's shipment.
- S12 Help, novedad and an early capture of a sale with the new row.

## Tasks
- [x] T1 Screen: the row, the chip, the list to confirm; captures (S2, S4, S12) - inline
- [x] T2 Table, migration and matching service (S1-S3, S7, S8, S10, S11) - inline
- [x] T3 One shared row in the list and Métricas (S4-S7, S9) - inline
- [x] T4 Worker job, script, confirm / reject endpoints (S2, S8, S10) - inline
- [x] T5 Help, novedad, reviews (S12) - inline

## Log
- L1 (28/12) "The owner's OK: GO to build the shipping cost in Ventas por fuera. Limits at the end of handoffs/ventas-fuera-costo-envio-tarea.md. RED first, Gentle AI, menu; capture of a sale with the new row early."
- Evidence: prod counts (gbs 28/12) in that file. All 162 sure ties are by order number, none by a number in the comment, so only the order number is built.
- Size: one PR on purpose (owner: one PR per feature).
- (28/12, relayed from piconf) "after a credit note + a new invoice of the same order, the shipment must MOVE to the new invoice, not count on both nor stay on the cancelled one. Cover it with a test." -> S13.
- GBP does not say which invoice a credit note cancels: same rule the loader uses (same customer and amount, any series), within the order.
- Migration: 20270198, on top of piconf's 20270197_sale_shipments (not on main yet: CI cannot pass before it merges).
- 2026-12-28, user: "#2915 is merged, main's migration head is now 20270197. Hang your 20270198 from it. menu asked to check that the shipping cost is not counted twice between #2915 (order) and yours (invoice): add a test." Done: `TestPedidoDePricing`. RED found that a shipment loaded from a Pricing sale was offered to any GBP invoice of the same customer; now it is never offered. With an order number it counts once, on the invoice.
- 2026-12-28: Gentle AI review of 87ebb9865 approved and acknowledged (6 warnings). Fixed with RED tests: an old tie comes back when its cancellation is undone; a credit note without order never cancels in two orders; the script's report subtracts what moves; a yes before the cost is known has its test. The migration order was solved by #2915.
- 2026-12-28, menu FAIL @73c4aa301, B1: "an order with two invoices where only one charges shipping counts the shipment 1.5 times". Fixed, RED first: when an invoice in force charges the shipping, the others of that shipment get no part (S6, S8).
- 2026-12-28, the pre-push hook stopped the push: with "Solo con ventas" (the page's default) Métricas dropped the shipping row, which has no units, and its cost. Fixed, RED first (S5): a shipping cost counts as activity outside canal ML; totals, group view, export, sellers and customers.

- 2026-12-28, owner, on the shipping line typed by hand ("¿usamos ahí lo que le pagamos de verdad a la mensajería?"): «sí, como en todos los casos de envío». Own change after #2920, branch `feat/ventas-fuera-envio-a-mano`, inline. The line at $ 0 or $ 1 takes the real cost when read, in place of the symbolic one; a cost above $ 1 or a user's cost fix is left alone and the script lists it. RED seen first in the list, Métricas and the script; then 180 + 686 backend tests passed on CT109. Native review approved `ec7dfce0c` with one non-blocking finding (a user's fix at $ 1 or less was hidden), fixed in the next commit, which the review did not see.

- 2026-12-28, orchestrator, after gbs's measure (2 invoices with item 460, $ 8,000): the owner's rule is general, so the catalogue lines 460/2953 follow it in the same branch. A shipping item stored at 0 takes the real cost of the shipment of its order number when read; two invoices of one order split it and a credit note takes nothing back. Left out: Tienda Nube lines with a carrier cost already stored (the credit note still reverses it, two invoices would each carry it, an estimate is not replaced), none in prod since 01/10. RED seen first (14 failures), then 796 backend tests passed on CT109.
