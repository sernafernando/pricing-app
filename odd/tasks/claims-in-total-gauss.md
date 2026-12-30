# A sale given back through a claim shows its real loss (Total Gauss and Métricas)
Branch `fix/claims-in-total-gauss`, stacked on #2974 (`feat/flex-cancelled-shipping-tick`). One PR, `size:exception`. Tests: `../../handoffs/run_tests.sh backend|frontend <FILES>` (CT109); full suites in CI.
Diagnosis and measures: `handoffs/ml-billing-flex-400.md`.

## Specs
- S1 Which sales: `cancelled`, refunded in full, not covered by ML and shipment `delivered`, in every mode. ML writes "cancelled" on a sale returned after a claim; it stops being 0. Not delivered stays as in #2974.
- S2 «Ya debería restarse los claims del total gauss»: its Total Gauss is what ML kept, minus our Flex logistics, minus ML's return charge, minus the product when it is lost (S5). A Flex cost not known yet = provisional, never 0.
- S3 ML's return charge: `ml_billing_charges` sub type `CDSD` less `BDSD`, by the sale it is linked to, without IVA (/1.21). Its own line. Also for a partial return («y las devoluciones parciales se tienen en cuenta o no?»). A charge or reversal that arrives later recomputes its sale. Only from the billing, so Mercado Pago's own movement never counts twice.
- S4 "ML gave us the money" = a payment with `status_detail` `bpp_covered` (proven by gbs with Mercado Pago's report), never the claim's flag or text. That payment counts as not refunded: the net is `net_received_amount` with its fees whole, and the sale is an ordinary sale in every screen, Métricas included. The flag and the net go in TOGETHER.
- S5 «1 Sí, a menos que ml nos haya dado el dinero, tal como dijiste o que lo cubra la mensajería si es flex.»: a product that did not come back is a loss at its frozen cost, unless it is on its way, S4, or the messenger covers it (hand mark of "Canceladas en viaje", not built yet). It needs PROOF that it did not come back: having no RMA is not proof.
- S6 «2 y Sí.»: the loss also lowers the Total Gauss of Métricas, on the sale's day and product, with no units and no gross: it is not a sale, and sell in / sell out must not consume units for it. The average markup does not change.
- S7 Every sale of the rule already stored is recomputed by a script: counts by default, `--apply` enqueues; it also writes the S4 flag of stored orders. Prod only with the owner's OK, asked apart.
- S8 One rule: `situacion_de_venta`, with a test per case (#2974 S11). Help and novedad in this PR.

## Tasks
- [x] T1 ML-covered payments count as not refunded (S4): flag (piconf's 7143b09bf) + net - inline
- [x] T2 Returned after delivery: the normal chain, not 0 (S1, S2, S8) - inline
- [x] T3 ML's return charge: line and triggers (S3) - inline
- [x] T4 Métricas: loss lines without units (S6) - inline
- [ ] T5 Lost product (S5) - its own PR: the proof is not in Pricing yet (see Log)
- [x] T6 Script (S7), help, novedad, label in the sale's panel (S8) - inline

## Log
- L1 (30/12) Orchestrator: "PR 2 queda sin pendientes: arrancalo, apilado sobre #2974 si hace falta." / "toma el commit de piconf 7143b09bf (...) y que entre JUNTO con el monto neto; la marca sola haria mostrar el costo entero como perdida. Revisa que mas lee covered_by_marketplace (Metricas incluida). Volver a marcar las ventas guardadas = script, se pide aparte."
- Readers of `covered_by_marketplace`: Métricas `_is_a_sale` (sale lines, last sales, so sell in / sell out / ads too), Ventas ML status filter and badge (`cancelled_ml_covered`), `compute.py`, `flex_cancelado.py` and its trigger. All want the same answer: a covered sale IS a sale.
- Risk: items 1, 3 and 4 (stored money, shared resolvers, triggers): independent verifier before the review.
- T1: a covered payment is read with no refund (`pagos_cubiertos.py`, where every formula reads payments). Test: a covered sale equals itself before the refund by every path. 897 existing tests green.
- T2-T4: `ml_order_metrics.devuelta` tells Métricas which stored sales are returns, so `situacion_de_venta` is not written again in SQL. Their lines have no units and no gross: operations, last sale, sell in and sell out leave them out.
- ASSUMPTION (S6): the losses do not move the average markup, as the cancelled ones do not today. The owner only spoke of Total Gauss.
- T5 waits for two sources: piconf's stored returns (whether it came back) and, for "que lo cubra la mensajería", `cancelled_parcel_marks` with `kind='covered'` and `undone_at IS NULL` (pubml2, `feat/cancelled-in-transit`, migration 20270222; orchestrator, 30/12). Size measured by gbs: 22 sales, $941,810 since October.
- ML's Flex bonus stays in the net of a returned sale, as in a partial return: ML took it back in 18 of 36 and nothing we store says in which.
- (30/12) Orchestrator: "Numero de migracion: 20270223 es de piconf (feat/claims-read-mark). Usa 20270224 en PR 2; el encadenado se ajusta al hacer push."
- (30/12) Orchestrator: "No: el si del dueño fue solo para las 1.631 canceladas de Flex. Lo de las 814 devueltas por reclamo se le pregunta aparte, con el cambio por mes a la vista. [...] PR 2 queda en hold hasta su respuesta; prepará como frenar el recalculo si dice que no." The month query is at the end of `ml-billing-flex-400.md`, checked against `compute_order_metrics` in 9 cases (to the cent). The "no" is ready in the local branch `fix/claims-from-date`: one start date, older sales keep today's numbers.
- (30/12) gbs: the return charge is NOT inside the payment, so it is subtracted once. 157 sales with a charge have no stored payment: they have no Total Gauss before nor after.
- Given back more than billed (2 stored sales) is no line, never a gain.
- Wide run: the board read every publication when a pair only had a loss (`test_board_subrows_postgres.py`). Now those pairs come from the last-sale read, with no date.
- Independent verifier @9c6107d1b: S1-S3 and S6-S8 PASS; S4 FAIL in the coupon campaigns report, which read the refunds on its own: fixed, RED first. Left as notes: a returned sale without a frozen cost has no number (it was 0); one without a TP cost has no Total TP; Full stock (`costo_si/full_ml.py`) leaves out every cancelled sale, covered ones too.
- Native review (risk, resilience, reliability; granted): APPROVED @b0b8e69a9, acknowledged. Its warnings, fixed after it: (R4-001) a stored sale ML covered, still without the mark, would have been recomputed as a false loss before the script ran: the formulas now read the payment itself, with or without the mark; (R3-001) the coupon report applies the coverage per payment; (R3-002) Total TP of a returned sale pinned. (R4-002) the nightly check recomputes the old sales by itself: known, that is what the owner is being asked. (R4-003) a returned sale without a frozen cost has no number: left, its IVA rate is unknown too.
