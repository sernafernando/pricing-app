# Pricing bridge invoice

Lets the Pricing app issue electronic invoices and credit notes through Odoo, once each, and fixes two defects of
BCentral's foreign currency invoices. It depends on BCentral's `l10n_ar_afipws_fe` 18.0.1.5.0 and never edits it: if
that module is updated, nothing is issued until somebody reads again `do_pyafipws_request_cae`, `action_post`,
`get_connection`, `get_related_invoices_data`, `compute_taxes` and `_compute_qrcode`, runs these tests and changes
`TESTED_VERSION`. A change without a new version number is not noticed: keep BCentral's commit pinned.

No views.

## Which ARCA: homologation, until two switches say production

BCentral takes **production** when its parameter `afip.ws.env.type` is missing, empty or misspelled. With this module,
an invoice (or anything about the invoice services) only reaches ARCA when both system parameters agree, read each time:

| `afip.ws.env.type` | `pricing_bridge_invoice.environment` | Invoices go to |
|---|---|---|
| `homologation` | does not exist, or `homologation` | homologation |
| `production` | `production` | production |
| anything else, or they differ | | nowhere: it is refused, before logging in |

Creating the second parameter is the act that opens production. It is the owner's decision. Pricing has its own third
one, `ODOO_ARCA_AMBIENTE`, and refuses everything unless Odoo is in that same environment. Every request keeps the
environment it was sent to, and only those of the current one are looked up.

Before production: close BCentral's certificates and connections, which every internal user can read, private key
included; and pyafipws connects without checking the server's certificate.

## Every electronic invoice (WSFE), also the ones made by hand in Odoo

ARCA only refuses a number already taken; it cannot tell that a request is a repeated one. So:

1. Each request is written in `pricing.afip.request`, in its own transaction, before it is sent.
2. One invoice at a time enters each series (journal and document type).
3. From then until it is known what became of it, the invoice's customer, type, journal, point of sale, currency and
   amounts are frozen: if they changed, nothing is sent, and it cannot be deleted. Put it back as it was and post it.
4. If an answer was lost, or Odoo stopped before saving the CAE, the next invoice of that series first asks ARCA for that number. If it was issued, its CAE
   is given to its invoice. If ARCA does not answer, nothing is sent.

**What a person may see:** "ARCA does not answer whether an earlier invoice was issued" (try again later), or "It needs
a person": ARCA issued a number whose invoice was cancelled or deleted in Odoo, or that was changed and cannot be put back
as it was. Until that is solved, no invoice of that series is sent.

**How a person solves it:**

1. Look the number up in ARCA's own page, and see which sale it belongs to.
2. Enter that voucher in the accounting, or credit it in ARCA's own page, as the accountant says. Odoo refuses its credit
   note: this module has no approval of it written down. The same goes for invoices older than the module.
3. In the Odoo shell, with a backup, let the series go on. The number is in the message; the note is kept.

```python
requests = env["pricing.afip.request"].search([("number", "=", NUMBER), ("state", "in", ["open", "absent", "issued"])])
print(requests.read(["journal_id", "doc_type", "move_id", "state"]))  # it has to be only the one in the message
requests.solve("what was done, and who did it")
env.cr.commit()
```

That invoice is closed for good, whatever was found: its draft is never sent nor deleted, and Pricing keeps seeing its key
as `incierta`, with the note. If the sale turned out not to be invoiced, it is invoiced again with another key.

## Customers Pricing does not invoice

A contact with `pricing_block` (from `pricing_bridge_links`: its document is missing or wrong, for example) gets no new
invoice, from Pricing or by hand, electronic or not, nor do the contacts under it. The error says why. Pricing removes
the mark when the customer is corrected. Credit notes, and invoices ARCA already approved, go through.

## Taxes that ARCA would get wrong

BCentral tells VAT from the rest by its own mark on the tax group, `tax_type`, which Odoo's chart of accounts leaves empty.
Without it, VAT is sent as another tax ("tributo"). So nothing is sent, invoice or credit note, when a tax of the document:

| Its tax group | What to do |
|---|---|
| has a VAT code of ARCA and is not marked as VAT | set "Tipo de Impuestos" to IVA in Odoo |
| is "Exento" (code 2) and is not marked | set "Tipo de Impuestos" to Exentos |
| is "No Corresponde" (code 0) | use another tax: it is no rate of ARCA |
| is marked as VAT and has no VAT code | set its code |
| has no code of any kind | say which tax it is |
| is "No Gravado" (code 1) | nothing yet: BCentral adds its base to no amount. Allow it after trying it in homologation |

"Exento" with its mark is let through, and was not tried either.

## Credit notes

- Always with the letter, the customer's document and VAT condition, and the number ARCA approved in the invoice. If the
  customer's document changed in Odoo since, the credit note is refused with a message; never sent with a period.
- All the credit notes of an invoice, partial and drafts included, never add up to more than it. The invoice's row is
  locked and the sum is made when the note is created and again before it is sent.

## Foreign currency

| Sent to ARCA for USD 100 + 21 % at 1200 | BCentral alone | With this module |
|---|---|---|
| Exchange rate | 0.00 | 1200 |
| VAT | 25,200.00 | 21.00 |
| Total | 25,300.00 | 121.00 |

The QR carries the same rate and the customer document that were sent, and the accounting entry keeps the invoice's own.

## What Pricing calls, on `account.move`

| Method | What it does |
|---|---|
| `pricing_estado(clave)` | `inexistente`, `borrador`, `incierta`, `rechazada` or `emitida`, with number, CAE, QR and `ambiente` (which ARCA) |
| `pricing_emitir(clave, ambiente)` | Issues the draft with that key, or recovers it. An issued one is only returned |
| `pricing_acreditar(clave, clave_origen, motivo)` | Draft credit note for the whole invoice, while nothing of it is credited |
| `pricing_pdf(clave)` | The issued document's PDF, base64 |

The draft is created with Odoo's normal `create`, giving `pricing_clave` (unique), `pricing_huella` and, in foreign
currency, `pricing_cotizacion` (pesos per unit) and `invoice_currency_rate` (its inverse).

The calling user needs `account.group_account_invoice`, and `base.group_partner_manager` to keep the customer's fiscal
data up to date.

## Install

Only after the owner's OK, in homologation first, with a fresh backup. Update the apps list and install
**Pricing bridge invoice**. It adds three columns, one unique index and one table.

## Tests

Odoo `TransactionCase`, tag `/pricing_bridge_invoice`; ARCA is a stand-in. Do not run them on the real database
(one exception, below).
`arca.py` and the foreign currency fix also run in Pricing's own CI
(`backend/tests/services/odoo/test_odoo_arca_addon*.py`), and the credit limit there on Postgres with two sessions.

**One exception on the real database**, agreed on 23/12/2026 because this Odoo has no test copy: the runs before the
pilot of the customers' load. All of this has to hold:

- inside the installation window, with Odoo stopped, after that window's backup and after installing this version;
- before the pilot, and before Odoo is started again;
- only `--test-tags pricing_bridge_invoice`, without `-i` or `-u`, with `--no-http --workers=0 --stop-after-init`;
- everything is rolled back: Odoo undoes each test and forbids saving inside one. The rows are counted before and after,
  and if they differ the backup is restored;
- the run says how many tests passed, and it is all of them;
- somebody read the tests of the exact commit installed and confirmed that they call neither ARCA nor mail and use up no
  real numbering. A change in the tests, in BCentral or in Odoo asks for reading them again.

Any other time, use a throwaway database.
