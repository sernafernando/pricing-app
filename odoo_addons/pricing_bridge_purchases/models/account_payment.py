from odoo import fields, models


class AccountPayment(models.Model):
    """The order a payment is of, and which one of its payments it is. Together they never repeat."""

    _inherit = "account.payment"

    pricing_order_id = fields.Many2one(
        "purchase.order", "Pricing purchase", index=True, copy=False, readonly=True, ondelete="restrict"
    )
    pricing_position = fields.Integer("Payment of the Pricing purchase", copy=False, readonly=True)

    def init(self):
        super().init()
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS account_payment_pricing_position_uniq"
            " ON account_payment (pricing_order_id, pricing_position) WHERE pricing_order_id IS NOT NULL"
        )
