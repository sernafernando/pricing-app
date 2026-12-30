Ask ML for the return of a claim also when the claim does not name it, and complete the ones stored without it.
Branch `fix/claims-return-not-named` from main; one PR, no migration. Tests: `handoffs/run_tests.sh`.

## Specs
- S1 Owner: «hay que consultarlos igual, si querés con menos periodicidad pero tenemos que tener la data si aparece en algún momento». The return is asked for of EVERY claim with none stored, open or new, whatever it names and however it ended. "«No existe» = HTTP 200 con code 404 en el cuerpo; 401 y 429 en el cuerpo son «no contestó», se reintenta y se frena."
- S2 "«No existe» según ML no es una falla ni borra lo guardado; se vuelve a preguntar espaciado como los demás".
- S3 Owner, on completing the 715 closed ones too («agrega la devolución que falta en cada reclamo y no toca facturas ni stock»): «dale, arreglalo». Only item_returned without a stored return (715 closed, 15 open). Not the other load of 2,811. The closed ones with another ending (~344) wait for his answer: one place, `pending.PAST_ENDINGS`.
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
- (30/12 12:52) gbs asked ML 28 times: no ending tells who has a return, and 321 open claims with no ending have none stored. The list is gone: every claim is asked. ML's 404 body confirmed, now the fixture. A 429 in the body stops the run for 5 minutes.
- CORRECTION: the open ones are read whole, so a claim ML already closed is stored as closed. That moves the cards of Reclamos ML and, in Ventas ML, takes the sale out of "in dispute" (`operation_status.SETTLED_CLAIM_STATUSES`). Said to the orchestrator before offering.
- "There is none" is asked again after 1 day, doubling up to 7. The waits live in memory: a restart asks once more for all of them.
- A return stored without its review leaves `read_at` = 1970, so it is read again also when no notice comes.
- Native review @ac99d6ca5 (resilience, reliability; granted): approved. Fixed after it: an endless 429 is reported as an outage, also in the runs it skips; a 429 while asking whether ML is down counts; the closed ones never read whole go before those ML has no return for, so restarts cannot starve them.
- (30/12 13:00) Orchestrator: "NINGÚN reclamo puede quedar «abierto» en Pricing si ML lo cerró, tenga o no devolución guardada." It was not so: an open claim that already had its return stored and was never read whole was left out. Now every claim not closed is due, read or not, with or without a return, and then every day. Test per status, return and `read_at`.
- CORRECTION of the correction: `ml_operation_links` is empty in prod, so Ventas ML's "in dispute" does not change with this.
