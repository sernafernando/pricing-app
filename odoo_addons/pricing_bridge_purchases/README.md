# Pricing bridge purchases

Lets the Pricing app make a purchase order, enter its supplier's invoice and pay it, once each. No views. Nothing is
sent to ARCA or by mail.

## The calls (`purchase.order`)

Each one happens whole or not at all, can be repeated, and answers how the order is left: total, invoices, payments and
what is owed.

| Method | What it does |
|---|---|
| `pricing_send(key, fingerprint, content)` | Makes and confirms the order. The same key with other content is refused |
| `pricing_bill(key, number, date)` | Enters and posts the supplier's invoice A for the whole order |
| `pricing_pay(key, position, journal_id, amount, date)` | Makes the 1st, 2nd... payment, posts it and matches it with the invoice |
| `pricing_undo_payment(key, position)`, `pricing_undo_bill(key, number)` | Cancel them. They stay in Odoo as cancelled |
| `pricing_cancel(key)` | Cancels an order without invoice or payments. One that never arrived is written down, and is refused if it arrives later |
| `pricing_read(keys)`, `pricing_sources()` | Only read: orders, and cajas and banks with their balance |

**Never paid twice.** Pricing says which payment of the order it is making. A repeated call finds that payment; one that
did not see the others is refused, and so is one bigger than what is owed, or any while another is in draft in Odoo. Two unique indexes stand behind it.

**The invoice may come before or after the payment.** They are matched when the second one arrives.

**Each person with their own user.** Pricing calls with the key of whoever is acting, so Odoo has them as the author of
the order, the invoice and the payment. The group gives no right over them, nor over the branch, that is not added to the
person's companies: only these methods can be called. Who may do which step is decided in Pricing,
not here: Pricing's users have no password in Odoo and their key never leaves Pricing, so nobody calls these methods
by another way. **Don't give the group to a user who signs in to Odoo or holds a key of their own**: it could do every
step.

**Coming from 18.0.1.0.0**, where the branch was the user's: write the parameter of step 2, or every call is refused.

**What is owed** = what is left of its invoices + what is not invoiced yet - payments without an invoice. It does not use
Odoo's own "paid" label: with a payment method that has no account, Odoo gives the invoice as paid without moving the
caja. Such a caja or bank is refused.

## Setting it up, once

1. Install it, with a backup. It needs `pricing_bridge_links`.
2. Write the branch's id in the system parameter `pricing_bridge_purchases.company_id`. It has to be a branch: with a
   main company, or empty, every call is refused.
3. Add `pricing_bridge_purchases.group_purchases` to the parameter `pricing_bridge.allowed_groups`, so Pricing can give it
   to the people who use its purchases.
4. Turn on "Use Documents?" in the branch's purchase journal, the only one of its own.
5. Give each caja and bank of the branch its own account in its payment methods.
6. Write Pricing's number (`pricing_supp_id`) in the supplier's contact.

## What it does not see

- **A payment made by hand in Odoo and not matched with the invoice.** Pricing would let the same be paid again.
- An invoice in draft stops loading another one and cancelling the order, until somebody cancels it in Odoo.

## Uninstalling it

The orders, invoices and payments stay, but without their number of Pricing. **Turn `ODOO_PURCHASES_ON` off in Pricing
first.** Installed again, it recognises its old orders by their origin and refuses to make, pay or cancel them until
somebody writes their number back. It does not if that origin was changed by hand.

## For now

Only the company's currency, invoice A, and no perceptions: the invoice's total is the order's. Between Pricing's total
and Odoo's, one cent per line is accepted, because Odoo rounds the VAT of the whole order.

## Tests

`tests/` runs inside Odoo (`--test-tags pricing_bridge_purchases`) and undoes everything. `rules.py` is also covered in
Pricing's `backend/tests/services/odoo/test_odoo_purchases_addon.py`.
