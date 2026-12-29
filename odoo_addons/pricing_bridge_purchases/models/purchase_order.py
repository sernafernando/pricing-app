from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .. import rules

GROUP = "pricing_bridge_purchases.group_purchases"
# The id of the only branch these methods work in. Not set, or not of a branch: they all refuse.
BRANCH = "pricing_bridge_purchases.company_id"
# No mail and no history of each field: nobody is told of what Pricing makes. Confirming an order still adds its supplier
# as a follower, as Odoo always does.
QUIET = {
    "tracking_disable": True,
    "mail_create_nolog": True,
    "mail_create_nosubscribe": True,
    "mail_notrack": True,
}
VAT_CODES = ("4", "5", "6")  # 10.5, 21 and 27 %
INVOICE_A = "1"


class PurchaseOrder(models.Model):
    """Pricing's purchase orders. Each `pricing_*` method below is one call of Pricing: all of it happens or none, and
    repeating it is safe. They answer how the order is left (`_pricing_state`).

    Two calls at once on an order: the second one is run again by Odoo, over what the first one left, because each of
    them writes the order's row (`_pricing_take`).
    """

    _inherit = "purchase.order"

    pricing_key = fields.Char("Pricing purchase", copy=False, readonly=True)
    pricing_fingerprint = fields.Char("Content sent by Pricing", copy=False, readonly=True)
    pricing_changes = fields.Integer("Calls of Pricing that changed it", copy=False, readonly=True)
    pricing_payment_ids = fields.One2many("account.payment", "pricing_order_id", "Payments made by Pricing", copy=False)

    def init(self):
        super().init()
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS purchase_order_pricing_key_uniq"
            " ON purchase_order (pricing_key) WHERE pricing_key <> ''"
        )

    # --- Who and where ---------------------------------------------------------------------------------------------

    @api.model
    def _pricing_branch(self):
        """This model with every right, in the branch written in `BRANCH` and no other. What is made is by the person who
        calls, whose own companies and rights don't count: the group only lets him call these methods."""
        if not self.env.user.has_group(GROUP):
            raise AccessError("Tu usuario de Odoo no tiene habilitadas las compras de Pricing.")
        branch = self.env["ir.config_parameter"].sudo().get_param(BRANCH) or ""
        company = self.env["res.company"].sudo().browse(int(branch) if branch.isdecimal() else []).exists()
        if not company.parent_id or not company.active:
            raise UserError("En Odoo falta indicar en qué sucursal se hacen las compras de Pricing.")
        return self.sudo().with_context(**QUIET, allowed_company_ids=company.ids)

    def _pricing_find(self, key):
        if not key:
            raise UserError("Falta el número de la compra.")
        orders = self._pricing_branch()
        order = orders.search([("pricing_key", "=", key)])
        if order and order.company_id != order.env.company:
            raise AccessError("Esa compra es de otra empresa.")
        # Uninstalling this module deletes `pricing_key`, but not what Odoo keeps of it.
        mine = [("company_id", "=", orders.env.company.id), ("pricing_key", "=", False)]
        forgotten = orders.search([("origin", "=", key), *mine], limit=1)
        if not order and forgotten:
            raise UserError(f"Esa compra ya está en Odoo como {forgotten.name}, sin su número de Pricing.")
        return order

    def _pricing_take(self, key, cancelled=False):
        """The confirmed order, that no other call changes until this one ends. With `cancelled`, also one that somebody
        cancelled in Odoo: what was paid of it has to be possible to undo."""
        order = self._pricing_find(key)
        if not order:
            raise UserError("La compra todavía no está en Odoo.")
        self.env.cr.execute("SELECT id FROM purchase_order WHERE id = %s FOR UPDATE NOWAIT", (order.id,))
        order.pricing_changes += 1
        order.flush_recordset()
        if order.state not in ("purchase", "done") and not (cancelled and order.state == "cancel"):
            raise UserError("La compra está cancelada en Odoo.")
        return order

    def _pricing_today(self):
        return fields.Date.context_today(self.with_context(tz="America/Argentina/Buenos_Aires"))

    def _pricing_only(self, model, domain, what):
        found = self.env[model].search(domain, limit=2)
        if len(found) != 1:
            raise UserError(f"{what}: {'está repetido' if found else 'no está'} en Odoo.")
        return found

    # --- The order -------------------------------------------------------------------------------------------------

    @api.model
    def pricing_send(self, key, fingerprint, content):
        """Makes and confirms the order. `content`: `supplier_id` (Pricing's), `currency` (the branch's), `total`, and
        `lines`, each one with `item_id`, `name`, `quantity`, `unit_cost`, `discount` and `vat`."""
        orders = self._pricing_branch()
        if not fingerprint or not content["lines"]:
            raise UserError("Faltan los productos de la compra.")
        order = self._pricing_find(key)
        if order:
            if order.pricing_fingerprint != fingerprint:
                raise UserError("Esa compra ya está en Odoo con otro contenido.")
            if order.state == "cancel":
                raise UserError("La compra está cancelada en Odoo.")
            return order._pricing_state()
        keys = orders.env["pricing.purchase.key"]
        known = keys.search([("key", "=", key)])
        if known:
            why = "Esa compra ya se canceló." if known.cancelled else "Esa compra estaba en Odoo y alguien la borró."
            raise UserError(why)
        keys.create({"key": key})
        if content["currency"] != orders.env.company.currency_id.name:
            raise UserError(f"Las compras en {content['currency']} todavía no se cargan en Odoo.")
        supplier = orders._pricing_only(
            "res.partner", [("pricing_supp_id", "=", content["supplier_id"])], "El proveedor"
        )
        order = orders.create(
            {
                "partner_id": supplier.id,
                "company_id": orders.env.company.id,
                "currency_id": orders.env.company.currency_id.id,
                "origin": key,
                "pricing_key": key,
                "pricing_fingerprint": fingerprint,
                "order_line": [(0, 0, orders._pricing_line(line)) for line in content["lines"]],
            }
        )
        order.button_confirm()
        if order.state != "purchase":
            raise UserError("Odoo no confirmó la compra: pide otra aprobación.")
        # Odoo rounds the VAT of the whole order, and Pricing that of each line.
        difference = abs(rules.money(order.amount_total) - rules.money(content["total"]))
        if difference > rules.CENT * len(content["lines"]):
            raise UserError(f"El total en Odoo es {order.amount_total:.2f} y en Pricing {content['total']}.")
        return order._pricing_state()

    def _pricing_line(self, line):
        product = self.env["product.product"].with_context(active_test=False)
        product = product.search([("pricing_item_id", "=", line["item_id"])], limit=1)
        if not product:
            raise UserError(f"{line['name']}: no está en Odoo.")
        vat = self._pricing_only(
            "account.tax",
            [
                *self.env["account.tax"]._check_company_domain(self.env.company),
                ("type_tax_use", "=", "purchase"),
                ("amount_type", "=", "percent"),
                ("amount", "=", float(line["vat"])),
                ("tax_group_id.l10n_ar_vat_afip_code", "in", VAT_CODES),
            ],
            f"El IVA de compras de {line['vat']} %",
        )
        return {
            "product_id": product.id,
            "name": line["name"],
            "product_qty": line["quantity"],
            "product_uom": product.uom_id.id,
            "price_unit": float(line["unit_cost"]),
            "discount": float(line["discount"]),
            "taxes_id": [(6, 0, vat.ids)],
            "date_planned": fields.Datetime.now(),
        }

    @api.model
    def pricing_cancel(self, key):
        """Cancels the order, once its invoice and payments are undone. One that never arrived counts as cancelled."""
        if not self._pricing_find(key):
            keys = self._pricing_branch().env["pricing.purchase.key"]
            if not keys.search([("key", "=", key)]):
                keys.create({"key": key, "cancelled": True})
            return {"state": "absent"}
        order = self._pricing_take(key, cancelled=True)
        order._pricing_refuse_draft()
        if order._pricing_bills() or order._pricing_payments():
            raise UserError("La compra tiene una factura o un pago. Primero hay que anularlos.")
        if order.state != "cancel":
            order.button_cancel()
        return order._pricing_state()

    # --- The supplier's invoice ------------------------------------------------------------------------------------

    def _pricing_invoice_a(self):
        return self._pricing_only(
            "l10n_latam.document.type", [("code", "=", INVOICE_A), ("country_id.code", "=", "AR")], "La factura A"
        )

    def _pricing_bills(self):
        return self.order_line.invoice_lines.move_id.filtered(
            lambda move: move.state == "posted" and move.move_type == "in_invoice"
        )

    def _pricing_refuse_draft(self):
        """One made by hand, or taken back to draft: posted later, the purchase would be owed twice."""
        if self.order_line.invoice_lines.move_id.filtered(lambda move: move.state == "draft"):
            raise UserError("La compra tiene una factura en borrador en Odoo. Primero hay que cancelarla ahí.")

    def _pricing_payments(self):
        return self.pricing_payment_ids.filtered(lambda payment: payment.state not in ("canceled", "rejected"))

    @api.model
    def pricing_bill(self, key, number, date):
        """Enters and posts the supplier's invoice A for the whole order, and matches what was already paid."""
        order = self._pricing_take(key)
        document = order._pricing_invoice_a()
        number = document._format_document_number(number)
        bills = order._pricing_bills()
        if bills:
            if len(bills) == 1 and bills.l10n_latam_document_number == number and str(bills.invoice_date) == date:
                return order._pricing_state()
            raise UserError("La compra ya tiene una factura cargada.")
        order._pricing_refuse_draft()
        if fields.Date.to_date(date) > order._pricing_today():
            raise UserError("La fecha de la factura no puede ser futura.")
        # Of the branch itself: the company's journals are visible from it too.
        journal = order._pricing_only(
            "account.journal",
            [("company_id", "=", order.company_id.id), ("type", "=", "purchase")],
            "El diario de compras de la sucursal",
        )
        if not journal.l10n_latam_use_documents:
            raise UserError(f"El diario «{journal.name}» no tiene prendido «usa documentos».")
        lines = []
        for line in order.order_line:
            # The whole of what was ordered, whatever its product says about being received first.
            lines.append((0, 0, {**line._prepare_account_move_line(), "quantity": line.product_qty}))
        bill = (
            order.env["account.move"]
            .with_context(default_move_type="in_invoice")
            .create(
                {
                    **order._prepare_invoice(),
                    "journal_id": journal.id,
                    "invoice_date": date,
                    "l10n_latam_document_type_id": document.id,
                    "l10n_latam_document_number": number,
                    "invoice_line_ids": lines,
                }
            )
        )
        if order.currency_id.compare_amounts(bill.amount_total, order.amount_total):
            raise UserError(f"La factura da {bill.amount_total:.2f} y la compra {order.amount_total:.2f}.")
        bill.action_post()
        order._pricing_match()
        return order._pricing_state()

    @api.model
    def pricing_undo_bill(self, key, number):
        """Cancels that invoice. What was paid of it stays paid, without an invoice."""
        order = self._pricing_take(key, cancelled=True)
        number = order._pricing_invoice_a()._format_document_number(number)
        entered = order.order_line.invoice_lines.move_id.filtered(
            lambda move: move.move_type == "in_invoice" and move.l10n_latam_document_number == number
        )
        if not entered:
            raise UserError(f"La compra no tiene la factura {number} en Odoo.")
        order._pricing_refuse_draft()
        (entered & order._pricing_bills()).button_cancel()  # nothing, if it was already cancelled
        return order._pricing_state()

    # --- Payments --------------------------------------------------------------------------------------------------

    def _pricing_sources(self):
        """The branch's own cajas and banks, with the way of paying out of each one: none when its account is not set,
        because Odoo would give the invoice as paid without moving the caja."""
        journals = self.env["account.journal"].search(
            [("company_id", "=", self.env.company.id), ("type", "in", ("cash", "bank"))], order="type desc, id"
        )
        ways = {}
        for journal in journals:
            lines = journal.outbound_payment_method_line_ids
            ways[journal] = lines.filtered(lambda way: way.payment_account_id == way.journal_id.default_account_id)[:1]
        return ways

    @api.model
    def pricing_sources(self):
        """Where it can be paid from, with the balance of each one."""
        orders = self._pricing_branch()
        found = []
        for journal, way in orders._pricing_sources().items():
            domain = [
                ("account_id", "=", journal.default_account_id.id),
                ("company_id", "=", journal.company_id.id),
                ("parent_state", "=", "posted"),
            ]
            total = "amount_currency:sum" if journal.currency_id else "balance:sum"
            ((balance,),) = orders.env["account.move.line"]._read_group(domain, [], [total])
            found.append(
                {
                    "id": journal.id,
                    "name": journal.name,
                    "type": journal.type,
                    "currency": (journal.currency_id or journal.company_id.currency_id).name,
                    "balance": str(rules.money(balance or 0)),
                    "ready": bool(way),
                }
            )
        return found

    @api.model
    def pricing_pay(self, key, position, journal_id, amount, date):
        """Makes the `position`-th payment of the order (1 the first), posts it and matches it with its invoice."""
        order = self._pricing_take(key)
        asked = rules.Payment(position, journal_id, rules.money(amount), date)
        try:
            if rules.check_payment(asked, order._pricing_paid(), order._pricing_owed()) == rules.DONE:
                return order._pricing_state()
        except rules.Refused as refused:
            raise UserError(str(refused)) from refused
        if fields.Date.to_date(date) > order._pricing_today():
            raise UserError("La fecha del pago no puede ser futura.")
        ways = {journal.id: (journal, way) for journal, way in order._pricing_sources().items()}
        if journal_id not in ways:
            raise UserError("Esa caja o banco no es de la sucursal.")
        journal, way = ways[journal_id]
        if not way:
            raise UserError(f"«{journal.name}» no tiene su cuenta puesta en el medio de pago: no se pagó nada.")
        if (journal.currency_id or journal.company_id.currency_id) != order.currency_id:
            raise UserError(f"«{journal.name}» no está en la moneda de la compra.")
        payment = order.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": order.partner_id.commercial_partner_id.id,
                "company_id": order.company_id.id,
                "journal_id": journal.id,
                "payment_method_line_id": way.id,
                "currency_id": order.currency_id.id,
                "amount": float(asked.amount),
                "date": date,
                "memo": key,
                "pricing_order_id": order.id,
                "pricing_position": position,
            }
        )
        payment.action_post()
        if payment.move_id.state != "posted":
            raise UserError("Odoo no hizo el asiento del pago: no se pagó nada.")
        order._pricing_match()
        return order._pricing_state()

    @api.model
    def pricing_undo_payment(self, key, position):
        order = self._pricing_take(key, cancelled=True)
        payment = order.pricing_payment_ids.filtered(lambda p: p.pricing_position == position)
        if not payment:
            raise UserError("Ese pago no está en Odoo.")
        if payment.state != "canceled":
            payment.action_cancel()
        return order._pricing_state()

    def _pricing_payable(self, moves):
        return moves.line_ids.filtered(
            lambda line: line.account_id.account_type == "liability_payable" and line.parent_state == "posted"
        )

    def _pricing_match(self):
        """Matches this order's payments with its invoice, whichever came first."""
        lines = self._pricing_payable(self._pricing_bills() | self._pricing_payments().move_id)
        for account in lines.account_id:
            left = lines.filtered(lambda line: line.account_id == account and not line.reconciled)
            if len({line.balance > 0 for line in left}) == 2:
                left.reconcile()

    # --- What Pricing is told --------------------------------------------------------------------------------------

    def _pricing_paid(self):
        """Every payment Pricing made, the undone ones too."""
        payments = []
        for payment in self.pricing_payment_ids.sorted("pricing_position"):
            loose = sum(self._pricing_payable(payment.move_id).mapped("amount_residual"))
            payments.append(
                rules.Payment(
                    payment.pricing_position,
                    payment.journal_id.id,
                    rules.money(payment.amount),
                    str(payment.date),
                    payment.state in ("canceled", "rejected"),
                    payment.state == "draft",
                    abs(rules.money(loose)),
                )
            )
        return payments

    def _pricing_owed(self):
        bills = [
            rules.Bill(rules.money(bill.amount_total), rules.money(bill.amount_residual))
            for bill in self._pricing_bills()
        ]
        return rules.owed(rules.money(self.amount_total), bills, self._pricing_paid())

    def _pricing_state(self):
        """Read again from the database: what this call has just done has to be in it."""
        self.env.flush_all()
        self.env.invalidate_all()
        return self._pricing_describe()

    def _pricing_describe(self):
        self.ensure_one()
        names = {payment.pricing_position: payment.journal_id.name for payment in self.pricing_payment_ids}
        owed = self._pricing_owed()
        return {
            "id": self.id,
            "name": self.name,
            "state": self.state,
            "fingerprint": self.pricing_fingerprint,
            "total": str(rules.money(self.amount_total)),
            "owed": str(owed),
            "paid": self.state in ("purchase", "done") and owed <= 0,
            "bills": [
                {
                    "number": bill.l10n_latam_document_number,
                    "date": str(bill.invoice_date),
                    "total": str(rules.money(bill.amount_total)),
                    "owed": str(rules.money(bill.amount_residual)),
                }
                for bill in self._pricing_bills().sorted("id")
            ],
            "payments": [
                {
                    "position": payment.position,
                    "source": names[payment.position],
                    "amount": str(payment.amount),
                    "date": payment.date,
                    "undone": payment.undone,
                }
                for payment in self._pricing_paid()
            ],
        }

    @api.model
    def pricing_read(self, keys):
        """How each order is, by its number. The ones that are not in Odoo are not in the answer."""
        orders = self._pricing_branch()
        found = orders.search([("pricing_key", "in", keys), ("company_id", "=", orders.env.company.id)])
        return {order.pricing_key: order._pricing_describe() for order in found}
