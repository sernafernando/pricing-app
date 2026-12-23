# Pricing bridge invoice

Lets the Pricing app issue electronic invoices and credit notes through Odoo, once each, and fixes two defects of
BCentral's foreign currency invoices. It depends on BCentral's `l10n_ar_afipws_fe` 18.0.1.5.0 and never edits it: if
that module is updated, read again `do_pyafipws_request_cae`, `compute_taxes` and `_compute_qrcode`.

No views. Which ARCA is used (homologation or production) stays in Odoo's own configuration.

## Every electronic invoice (WSFE), also the ones made by hand in Odoo

ARCA only refuses a number already taken; it cannot tell that a request is a repeated one. So:

1. Each request is written in `pricing.afip.request`, in its own transaction, before it is sent.
2. One invoice at a time enters each series (journal and document type).
3. If an answer was lost, or Odoo stopped before saving the CAE, the next invoice of that series first asks ARCA for that number. If it was issued, its CAE
   is given to its invoice. If ARCA does not answer, nothing is sent.

**What a person may see:** "ARCA does not answer whether an earlier invoice was issued" (try again later), or "It needs
a person": ARCA issued a number whose invoice was changed or deleted in Odoo. Until that is solved, no invoice of that
series is sent.

**How a person solves it:**

1. Look the number up in ARCA's own page, and see which sale it belongs to.
2. Enter that voucher in the accounting, or credit it, as the accountant says.
3. In the Odoo shell, with a backup, let the series go on. The number is in the message; the note is kept.

```python
requests = env["pricing.afip.request"].search([("number", "=", NUMBER), ("state", "in", ["open", "absent", "issued"])])
print(requests.read(["journal_id", "doc_type", "move_id", "state"]))  # it has to be only the one in the message
requests.solve("what was done, and who did it")
env.cr.commit()
```

## Foreign currency

| Sent to ARCA for USD 100 + 21 % at 1200 | BCentral alone | With this module |
|---|---|---|
| Exchange rate | 0.00 | 1200 |
| VAT | 25,200.00 | 21.00 |
| Total | 25,300.00 | 121.00 |

The QR carries the same rate, and the accounting entry keeps the invoice's own.

## What Pricing calls, on `account.move`

| Method | What it does |
|---|---|
| `pricing_estado(clave)` | `inexistente`, `borrador`, `incierta`, `rechazada` or `emitida`, with number, CAE and QR |
| `pricing_emitir(clave)` | Issues the draft with that key, or recovers it. An issued one is only returned |
| `pricing_acreditar(clave, clave_origen, motivo)` | Draft credit note for the whole invoice, one per invoice |
| `pricing_pdf(clave)` | The issued document's PDF, base64 |

The draft is created with Odoo's normal `create`, giving `pricing_clave` (unique), `pricing_huella` and, in foreign
currency, `pricing_cotizacion` (pesos per unit) and `invoice_currency_rate` (its inverse).

The calling user needs `account.group_account_invoice`, and `base.group_partner_manager` to keep the customer's fiscal
data up to date.

## Install

Only after the owner's OK, in homologation first, with a fresh backup. Update the apps list and install
**Pricing bridge invoice**. It adds three columns, one unique index and one table.

## Tests

Odoo `TransactionCase`, tag `/pricing_bridge_invoice`; ARCA is a stand-in. Never run them on the real database.
`arca.py` and the foreign currency fix also run in Pricing's own CI
(`backend/tests/services/odoo/test_odoo_arca_addon.py`).
