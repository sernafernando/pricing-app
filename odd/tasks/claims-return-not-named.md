Ask ML for the return of a claim also when the claim does not name it, and complete the ones stored without it.
Branch `fix/claims-return-not-named` from main; one PR, no migration. Tests: `handoffs/run_tests.sh`.

## Specs
- S1 Owner: «hay que consultarlos igual, si querés con menos periodicidad pero tenemos que tener la data si aparece en algún momento». The return is asked for when the claim names it or ended in a way that has one (item_returned, warehouse_decision, return_expired, return_cancelled).
- S2 "«No existe» según ML no es una falla ni borra lo guardado; se vuelve a preguntar espaciado como los demás".
- S3 Owner, on completing the 715 closed ones too («agrega la devolución que falta en cada reclamo y no toca facturas ni stock»): «dale, arreglalo». Only item_returned without a stored return (715 closed, 15 open). Not the other load of 2,811.
- S4 "Que los tome solo el mismo lector, con su ritmo y sin empujar a los nuevos [...] Solo completa lo que falta, nunca pisa lo guardado."

## Tasks
- [x] T1 S1-S4: reader, order of the job, tests, help and news (inline)

## Log
- L1 (30/12) Task: `handoffs/claims-return-not-named-tarea.md`; the quotes above are from it.
- Cause: `seriales_claims._fetch_all_ml_endpoints` asked for the return only if `related_entities` named it, and `pending.due` looked for the lost ones in the same field. gbs: 730 claims, 16 of 16 asked had a return.
- Closed ones: only the return is asked (1 or 2 calls), because a whole reading would refresh other stored fields. 709 to 715 claims at 10 a minute at most, after the due ones: about 1 h 15 min and 715 to 1,430 calls.
- Assumption: ML's "there is none" is a body with code or status 404. Any other error counts as no answer and is asked again.
- What else moves: the cards and "Devoluciones al Local" of Reclamos ML count open claims only, so up to 15 more there. Nothing in Total Gauss, sale states, notices or RMA cases reads the return.
- Native review @17b3eaa86 (risk, resilience, reliability; granted): approved. Fixed after it: completing a return no longer moves `read_at` forward (it could hide a notice of the same minute); a review that is not answered is asked again; ML's 404 of a review is "there is none". A return still on its way is then followed by whole readings, as any other.
