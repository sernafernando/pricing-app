from odoo import fields, models


class CalendarEvent(models.Model):
    _name = "calendar.event"
    _inherit = ["calendar.event", "pricing.link.mixin"]

    # Only stored here: the Pricing app reads it and enforces it in its own API. Odoo's native rules are untouched
    # (owner 10/12: "no vamos a cambiar como funciona odoo, tendremos que adaptarnos").
    pricing_edicion = fields.Selection(
        [("organizador", "Only the organizer"), ("invitados", "The organizer and the attendees")],
        string="Pricing: who may edit",
        copy=False,
        help="The organizer's choice, set by the Pricing app on the events it creates, of who may edit the event "
        "inside Pricing. Odoo itself does not enforce it: Odoo's own rules apply in Odoo.",
    )
