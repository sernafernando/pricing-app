from odoo import fields, models


class ProductProduct(models.Model):
    """The Pricing product number on its Odoo product (odoo-roadmap P3). Pricing searches by it before creating, and
    the unique index refuses a second product for the same number."""

    _inherit = "product.product"

    pricing_item_id = fields.Integer("Pricing product", index=True, copy=False)

    def init(self):
        super().init()
        # One product per Pricing product; the products without one (NULL, or 0 once written empty) are many.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS product_product_pricing_item_id_uniq"
            " ON product_product (pricing_item_id) WHERE pricing_item_id > 0"
        )


class ProductCategory(models.Model):
    """The Pricing category (C<id>) or subcategory (S<id>) behind an Odoo product category."""

    _inherit = "product.category"

    pricing_clave = fields.Char("Pricing category", index=True, copy=False)

    def init(self):
        super().init()
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS product_category_pricing_clave_uniq"
            " ON product_category (pricing_clave) WHERE pricing_clave <> ''"
        )
