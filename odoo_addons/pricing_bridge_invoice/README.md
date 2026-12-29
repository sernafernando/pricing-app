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

1. Look the number up in ARCA's own page, and see whether it was issued and which sale it belongs to.
2. If it was issued and its invoice was changed in Odoo, put it back as it was (the message says what was sent). If it was
   issued and has to be undone, credit it in ARCA's own page, as the accountant says: that counts as **not** issued.
3. In the Odoo shell, with a backup, say what was found. The number is in the message; the note is kept.

```python
requests = env["pricing.afip.request"].search([("number", "=", NUMBER), ("state", "in", ["open", "absent", "issued"])])
print(requests.read(["journal_id", "doc_type", "move_id", "state"]))  # it has to be only the one in the message
requests.solve("what was found, and who found it", True)  # True: ARCA has it, and it stands. False: it does not
env.cr.commit()  # after an error, env.cr.rollback()
```

| | What it does | Then, in Pricing |
|---|---|---|
| `True` | Asks ARCA for that number. If it is this invoice, it gets its number and CAE and is posted, also if it had been cancelled. If ARCA does not say so, it is another voucher, or another invoice was sent with that number and is not solved yet, nothing changes | "Preguntar de nuevo": it is recorded as issued, with its PDF, and can be credited |
| `False` | Only keeps the note | "Cerrar sin factura": its sale can be invoiced again |

If its invoice is no longer in Odoo, `True` only keeps the note, which says so: enter the voucher in the accounting by hand. Odoo refuses
the credit note of an invoice with no approval written down here, as the ones older than this module. A wrong `False` can
be corrected with `True`, while nobody invoiced the sale again.

After `False` its draft is never sent nor deleted, and Pricing keeps seeing its key as `incierta`, with the note, until
somebody closes it there.

## Closing one from Pricing

`pricing_cerrar` closes a key that was not issued, so that its sale can be invoiced with another one. Only Odoo can
promise that the first one never comes out, so it is done here, holding the same lock an invoice is sent with.

| It answers | When | What was closed |
|---|---|---|
| `cerrada` | it was not issued, a person already solved it above with `False`, or it was already closed | the key, for good |
| `emitida` | it has its CAE | nothing |
| `ocupada` | it is being created, posted or sent at this moment | nothing |
| `incierta` | ARCA may have issued it and nobody solved it: do the three steps above first | nothing |
| `publicada` | it was posted without a CAE, in a journal that is not electronic | nothing |

A closed key stays in `pricing.closed.key` with its note. Its draft is cancelled. Setting it back to draft and posting it,
or a call of Pricing that arrives late with the same key, is refused, even if there was no draft yet.

## Customers Pricing does not invoice

A contact with `pricing_block` (from `pricing_bridge_links`: its document is missing or wrong, for example) gets no new
invoice, from Pricing or by hand, electronic or not, nor do the contacts under it. The error says why. Pricing removes
the mark when the customer is corrected. Credit notes, and invoices ARCA already approved, go through.

## Taxes: only VAT of 27, 21 and 10.5 %, for now

Alone or together, and with BCentral's mark on their tax group ("Tipo de Impuestos": IVA), which Odoo's chart of accounts
leaves empty: without it, VAT is sent as another tax ("tributo"). With any other tax in the document, nothing is sent,
invoice or credit note.

- **"No Gravado", "Exento" and 0 %:** Odoo deletes the tax entries of zero, and BCentral takes its amounts from them. A B
  with only "Exento" would add up as "No Gravado", so ARCA would probably approve it wrong.
- **The rest** (5 and 2.5 %, "No Corresponde", perceptions): never tried.

To enable one: try it in homologation, and add its code to `arca.VAT_RATES` only if what ARCA gets is right.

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
| `pricing_estado(clave)` | `inexistente`, `borrador`, `incierta`, `rechazada`, `cerrada` or `emitida`, with number, CAE, QR and `ambiente` (which ARCA) |
| `pricing_borrador(clave, contenido)` | Makes the draft, or puts the new content in the one that was not issued, and answers as `pricing_estado`. One issued, maybe issued or closed is not touched |
| `pricing_emitir(clave, ambiente)` | Issues the draft with that key, or recovers it. An issued one is only returned |
| `pricing_acreditar(clave, clave_origen, motivo)` | Draft credit note for the whole invoice, while nothing of it is credited |
| `pricing_cerrar(clave, nota)` | Closes a key that was not issued, or says why not |
| `pricing_pdf(clave)` | The issued document's PDF, base64 |

## Who calls

**Each person, with their own user.** The group "Pricing: sales invoices" (`group_invoices`) gives no right over invoices,
contacts or anything else: it only lets its people call these methods, which act by themselves, **in one company**, and
what is made is theirs. To set it up:

1. Write the company's id in the system parameter `pricing_bridge_invoice.company_id`. Empty, not a number, missing or
   archived: every call of that group is refused. An invoice of another company can be read, and nothing else.
2. Add `pricing_bridge_invoice.group_invoices` to the parameter `pricing_bridge.allowed_groups`, so Pricing can give it.

Give it only to the users Pricing makes: whoever has it can issue an invoice.

**Pricing's own user**, without that group, goes by its own rights: `account.group_account_invoice`, and
`base.group_partner_manager` to keep the customer's fiscal data up to date. It may also make the draft with Odoo's normal
`create`, giving `pricing_clave` (unique), `pricing_huella` and, in foreign currency, `pricing_cotizacion` (pesos per
unit) and `invoice_currency_rate` (its inverse).

Nothing of "never twice" looks at who calls: the key, the request written down before asking ARCA and the locks are the
same for everybody. What one person started, another one finishes.

## Install

Only after the owner's OK, in homologation first, with a fresh backup. Update the apps list and install
**Pricing bridge invoice**. It adds three columns, two unique indexes and two
tables.

## Tests

Odoo `TransactionCase`, tag `/pricing_bridge_invoice`; ARCA is a stand-in. Do not run them on the real database
(one exception, below).
They run whole in an empty Odoo with BCentral's public code, at the installed commit.
`arca.py` and the foreign currency fix also run in Pricing's own CI
(`backend/tests/services/odoo/test_odoo_arca_addon*.py`), and the credit limit and the
closing of a key there on Postgres with two sessions.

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
