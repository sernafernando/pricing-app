# Compras Pedidos / OP UX

Objective: Fix Estado vs Proceso payment axis, factura search on Pedidos+OP, OP Pedidos column from create (sin imputar), OP factura search.
Branch: `fix/compras-pedidos-op-ux` (base `upstream/main`)
Delivery: `ask-on-risk` / stacked-to-main if >400 lines; PR target `sernafernando/pricing-app:main`
Test runner: write focused unit/UI tests; prefer not to run full suites on this machine (local preference)

## Specs

- S1: "Estado=eje pago vía pagado_en/saldo, Proceso=logística" — When paid AND controlled: Estado shows Pagado (or Parcial); Proceso shows Controlado. When unpaid + controlled: Estado shows Cuenta corriente / unpaid signal; Proceso shows Controlado.
- S2: "q_factura contains en Pedidos UI" — SearchInput in TabPedidosCompra FiltersBar wired to `params.q_factura` (backend already exists). Do not mix pedido number into this field.
- S3: "pedidos_numeros también desde items_registrados/editados con estilo/leyenda 'sin imputar' hasta imputar" — derive numbers from events when no imputations; muted + mini legend "sin imputar"; after pay/imputación normal style. Populate create `_op_response` from same helper.
- S4: "buscador factura en OP" — same contains semantics; backend filter on `listar_ordenes_pago` + UI SearchInput in TabOrdenesPago; combinable with existing OP filters.

## Tasks

- T1 S1-S2 — inline — EstadoBadge + TabPedidos/ModalDetalle wire + q_factura Pedidos UI + tests — done — `d9d8dc893` — PR #2649
- T2 S3-S4 — inline — pedidos_numeros helper + schema flag + OP q_factura + UI + ayuda/novedad — done — `68dec97fe` — PR #2650

## Log

- L1: User brief at `/tmp/brief-compras-pedidos-op-ux.md` — execute end-to-end; lock summary (1)-(4); no pricing-bridge/Chicho; base upstream/main → PR main ≤400/PR; lint CI before push.
- L2: 2026-12-12 — Stacked PRs to main: #2649 (Pedidos Estado+q_factura, 121 lines), #2650 (OP nums+q_factura, 355 alone; merge after #2649). GGA via project `.gga` PROVIDER=cursor. Frontend full `npm run lint` still has pre-existing unrelated errors; changed files eslint clean. Backend ruff OK. Tests written; not run locally (machine preference).
