"""Own tax registry, part 1: ARCA (padron-propio-arca). Owner (23/12): "hay que hacer el padrón propio".

- `registry`: the switch and periods, and storing ARCA's answer per CUIT. Depends on nothing that decides a condition,
  so the AFIP corrector and the supplier button store their answers through it.
- `review`: the partners whose stored condition differs from ARCA's.
- `refresh`: asking ARCA, on demand (a customer's card) and at night (active partners).

It never changes an IVA condition: order flows keep reading `clientes_condicion_iva.condicion_iva_efectiva`.
"""
