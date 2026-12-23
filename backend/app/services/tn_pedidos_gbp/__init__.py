"""Pricing creates each Tienda Nube order in GBP (tn-pedidos-gbp, P2 + P3), behind a switch that starts OFF.

- `config`: the switch, its allowlist and "send from" date, with history.
- `envio`: one run of the sender (claim, live lookup, create, follow-ups), `tienda_nube.orders_gbp`.
- `cliente_tn`: creates the customer of a DNI or CUIT buyer with no match (a CUIT with ARCA's data), through the
  existing alta.
- `lookup`: GBP's orders of given TN orders, read live.
- `reporte`: the backlog comparison of the shadow against what GBP did.
"""
