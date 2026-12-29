from odoo import fields, models


class PricingPurchaseKey(models.Model):
    """Every purchase number Pricing sent or cancelled. The two calls write here first, so an order that Pricing gave up
    waiting for and cancelled can't appear later: the second one to write waits for the first, and then fails."""

    _name = "pricing.purchase.key"
    _description = "Purchase numbers of Pricing"
    _rec_name = "key"

    key = fields.Char(required=True, readonly=True)
    cancelled = fields.Boolean("Cancelled before it arrived", readonly=True)

    _sql_constraints = [("key_uniq", "unique(key)", "Esa compra se está guardando en Odoo. Probá de nuevo.")]
