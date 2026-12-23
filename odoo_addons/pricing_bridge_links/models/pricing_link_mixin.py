from odoo import fields, models


class PricingLinkMixin(models.AbstractModel):
    """Plain ids from the Pricing app, not relations: Odoo does not know Pricing's customers or employee files."""

    _name = "pricing.link.mixin"
    _description = "Link to a Pricing customer and employee file"

    pricing_cust_id = fields.Integer("Pricing customer", index=True, copy=False)
    pricing_legajo_id = fields.Integer("Pricing employee file", index=True, copy=False)
    pricing_ref = fields.Char("Pricing reference", copy=False)
