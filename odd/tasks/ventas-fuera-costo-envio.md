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
