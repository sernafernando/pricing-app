"""Mail templates: who sees, uses and changes each one (owner 17/12). The rules are `app.services.shared_texts`'s."""

from __future__ import annotations

from app.models.mail_template import MailTemplate, MailTemplateAssignment, MailTemplateVariable
from app.services.shared_texts import SharedTexts

TEMPLATES = SharedTexts(
    MailTemplate,
    MailTemplateAssignment,
    parent="template_id",
    order="name",
    answers=MailTemplateVariable,
    columns=("subject", "body"),
    screen_names=frozenset(
        {"empresa", "mail", "mi_mail"}
    ),  # KNOWN_FIELDS in frontend/src/components/mail/knownFields.js
)
