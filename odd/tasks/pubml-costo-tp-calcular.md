# Publicaciones ML — calculate and save with Costo TP (stage 2)

Objective: with "Costos TP" on, prices of TP store publications can be calculated and saved over the Costo TP, by hand and in bulk, warning about everything that moves.
Branch: `feat/pubml-costo-tp-calcular` (on top of #3005, `feat/pubml-costo-tp-ver`). Delivery: single-pr, size:exception, draft + hold, base main once #3005 is merged.
Test runner: `../../handoffs/run_tests.sh backend|frontend <touched files>` from the worktree's `backend`/`frontend`. Approved mock-up: `handoffs/diseno-pubml-costo-tp/maqueta-1366.png`.

## Specs

- S1: "calcular y guardar con costo TP, a mano y en masa, promos incluidas, con aviso de TODOS los avisos/listas que se mueven + confirmación."
- S2: In the panel the user chooses what the calculation is over: Costo SI or Costo TP. The price is worked out from the chosen cost; the cuotas rewritten in the same save are priced over that same cost. The stored markups stay over costo SI.
- S3: "El aviso cuenta TODOS los avisos y listas que se mueven, no solo los de la misma lista." Per store: active publications on every list the save rewrites (Clásica: 4, plus 17/14/13/23 when cuotas are recalculated; PVP: 12, plus 18/19/20/21; a cuota: its own list), and a line when Web Transferencia or Tienda Nube moves. Saving needs the confirmation when another store's publications move; the server refuses without it.
- S4: Bulk: TP products only in the TP store are calculated; those sharing a price with Gauss stay out unless the user includes them; TP without Costo TP and other stores stay out.
- S5: «sin costo TP»: the option is disabled and no other cost is used in its place.
- S6: Promos: "todo cálculo hecho a mano en la pantalla (markup → precio de promo, filtros y elección por markup, inscribir a mano o en masa; etapa 2)" goes over the Costo TP for TP store publications (places 4b and 6 of the handoff's table).
- S7: "'Hay mejores' automático y C1/C2 siguen sin tocar hasta que responda el dueño." Every caller that does not send the new option behaves exactly as before.
- S8: Only with `ml_metricas.ver_ganancia`, checked by the server.
- S9: Out of scope: prices of its own for the TP store.

## Tasks

- T1 S2,S3,S5,S7,S8 — Server: calculate and save one price over the chosen cost, and what a save moves — route: inline — status: done (15 tests; 710 in the files that use the price endpoints)
- T2 S4,S5,S7,S8 — Server: bulk over the Costo TP — route: inline — status: done (1f15c1a85, 21 tests + 1102 in the neighbour files)
- T3 S2,S3,S5 — Panel: choice of cost, notice and confirmation — route: inline — status: done (9b55699a6, 10 tests)
- T4 S4 — Bulk dialog — route: inline — status: done (6 tests + the dialog's old ones)
- T5 S6,S7 — Promos by hand — route: inline — status: done (place 4b and 6)
- T6 — Help, news, captures next to the mock-up, independent verification — route: verifier (high risk) — status: done

## Log

- L1 (30/12, orchestrator): "#3005 va a menu; no la toques salvo pedido. Podés empezar la etapa 2 en rama aparte: calcular y guardar con costo TP, a mano y en masa, promos incluidas, con aviso de TODOS los avisos/listas que se mueven + confirmación. 'Hay mejores' automático y C1/C2 siguen sin tocar hasta que responda el dueño."
- L2 (30/12, owner): «está bien la maqueta.» / «hiciste que costo tp aplique también a las promos de los productos de tienda tp si se tilda?»
- L3: Risk: item 3 (shared price endpoints) and money. gbs's count: 25 of 137 TP products share a list with Gauss.
- L4: T1: `sobre_costo=tp` + `confirmar_otras_tiendas` on calcular-por-markup, calcular-markup, set-rapido, recalcular-cuotas, set-cuota; `GET /precios/alcance`. Not counted: active publications in `ml_items` missing from `publicaciones_ml` (25 of TP): their list is unknown.
- L5: T3 decisions: the choice lives in the panel's Precios tab (mock-up). The price typed in the Precios view, Recalcular cuotas, the cuotas settings and the calculator show markups over the costo SI and stay there; `sobre_costo` was taken out of recalcular-cuotas (no caller). "Recalcular cuotas" over the Costo TP was not asked.
- L6: T5: the pick of "candidatas mejores" cannot differ between costs (same net over another cost of the same product keeps the order), so it stays over the costo SI with the C1/C2 limits and only its figures follow the tick.
- L7: Test order: T2 seen RED first (5 failing); T3-T5 written with their tests, not seen RED separately.
- L8: Independent verification @56c2bb0b2: S3 unmet in one race (the cuotas setting changed with the notice open), fixed with the value the notice used; publications of unknown list (linked in `ml_item_product_links`, no list in `publicaciones_ml`) are now counted as moved, which replaces the gap of L4; `/precios/alcance` asks for ver_ganancia; a typed cuota without Costo TP is 400; wording of a cleared price and of the bulk groups.
- L9: Native review of 564132bae approved (risk, reliability); its three observations fixed: the confirmation is a count (`otras_tiendas_confirmadas`, replaces the boolean of L4), a failed markup check asks instead of saving, a publication the ERP has under another product is counted.
- L10 (30/12, orchestrator): "No esperes: abrí ya la PR de la etapa 2 (borrador + hold, base main), con #3005 adentro y en el cuerpo «va después de #3005». Revisor: menu, sobre la diferencia desde 1e3aa0b3a. Decí en el cuerpo qué sigue con Costo SI (vista Precios, Recalcular cuotas, config de cuotas, calculadora) y verificá que la pantalla lo diga donde se guarda, así nadie cree que usa TP." Only the cuotas settings said it: added to the Precios view (cell, editor, confirmation), Recalcular cuotas, the calculator, and also the bulk Web Transf. and PVP. RED 6 failing, then green.
- L11: PR #3008 (GGA passed against #3005's branch: over main the prompt exceeded its limit). Its two observations fixed: the bulk confirms a count per product (`compartidas_confirmadas`, replaces `incluir_compartidas`), and a price set by markup also says when the other stores' markup could not be checked.
- L12: CI of 1d1064d7e red: `/api/precios/alcance` was not decided for the MCP; now in `EXCLUDED_ROUTES` (it only serves the notice before a save the MCP does not offer). tests/mcp on CT109: 1558 passed.
