from odoo import _, fields, models
from odoo.exceptions import AccessError

EDICION_ORGANIZADOR = "organizador"
EDICION_INVITADOS = "invitados"
# Fields only the organizer may write on a Pricing event, even when attendees may edit it.
CAMPOS_DEL_ORGANIZADOR = {"pricing_edicion", "user_id", "active"}  # archiving is a soft delete


class CalendarEvent(models.Model):
    _name = "calendar.event"
    _inherit = ["calendar.event", "pricing.link.mixin"]

    pricing_edicion = fields.Selection(
        [(EDICION_ORGANIZADOR, "Only the organizer"), (EDICION_INVITADOS, "The organizer and the attendees")],
        string="Pricing: who may edit",
        copy=False,
        help="Set by the Pricing app on the events it creates. Only the organizer changes or deletes an event marked "
        "'Only the organizer'; with 'The organizer and the attendees' the attendees may also change it, but only the "
        "organizer deletes it or changes this setting. Empty (events made in Odoo): Odoo's own rules.",
    )

    def _pricing_exigir_edicion(self, borrar=False, cambia_politica=False):
        """Refuse a change (or a deletion) of a Pricing event by someone the organizer did not allow.

        Superuser/sudo runs (Odoo's own controllers, crons and reminders) and Settings admins pass. Answering an
        invitation writes `calendar.attendee`, not the event, so attendees can always accept or decline."""
        if self.env.su or self.env.user.has_group("base.group_system"):
            return
        usuario = self.env.user
        for event in self.sudo():
            if not event.pricing_edicion or event.user_id == usuario:
                continue
            invitado = usuario.partner_id in event.partner_ids
            if event.pricing_edicion == EDICION_INVITADOS and invitado and not borrar and not cambia_politica:
                continue
            raise AccessError(_("Only the organizer may change or delete this event."))

    def write(self, vals):
        # Changing the organizer is the organizer's alone too: otherwise an attendee allowed to edit could make
        # themself the organizer, then delete the event or change who may edit it.
        self._pricing_exigir_edicion(cambia_politica=bool(CAMPOS_DEL_ORGANIZADOR & vals.keys()))
        return super().write(vals)

    def unlink(self):
        self._pricing_exigir_edicion(borrar=True)
        return super().unlink()
