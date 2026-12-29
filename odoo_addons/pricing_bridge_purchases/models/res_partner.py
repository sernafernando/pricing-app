from odoo import fields, models


class ResPartner(models.Model):
    """The Pricing supplier number on its Odoo contact."""

    _inherit = "res.partner"

    pricing_supp_id = fields.Integer("Pricing supplier", index=True, copy=False)

    def init(self):
        super().init()
        # One contact per Pricing supplier; the contacts without one (NULL, or 0 once written empty) are many.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS res_partner_pricing_supp_id_uniq"
            " ON res_partner (pricing_supp_id) WHERE pricing_supp_id > 0"
        )
