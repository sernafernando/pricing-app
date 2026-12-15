from odoo import fields, models


class ResPartner(models.Model):
    """The Pricing customer number on its Odoo contact (cargador-clientes S5, S7).

    Pricing creates each new customer in GBP first and then here, with the SAME number in `pricing_cust_id` and in
    the native Internal Reference (`ref`). Only `pricing_cust_id` is unique: it is the key Pricing searches by.
    """

    _inherit = "res.partner"

    pricing_cust_id = fields.Integer("Pricing customer", index=True, copy=False)

    def init(self):
        super().init()
        # One contact per Pricing customer; the contacts without one (NULL, or 0 once written empty) are many.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS res_partner_pricing_cust_id_uniq"
            " ON res_partner (pricing_cust_id) WHERE pricing_cust_id > 0"
        )
