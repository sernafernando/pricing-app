"""S3: the formatted body of a composed mail (bold, italics, lists, links), as its HTML part.

The HTML comes from the browser, so it is untrusted: it is sanitized here on a strict allowlist every time it is
used, whatever the client sent. No image, no style, no class, no event handler, no comment; only absolute http/https
links; script and style lose their contents too. The typed plain text stays the mail's text part.
"""

from __future__ import annotations

import re
from typing import Optional

import nh3

from app.services.mail import firmas

_TAGS = {"p", "br", "strong", "b", "em", "i", "ul", "ol", "li", "a"}
_ATTRIBUTES = {"a": {"href"}, "ol": {"start"}}
_LINK = re.compile(r"^https?://[^\s\"'<>]+$", re.IGNORECASE)
_LIST_TAG = re.compile(r"<(ul|ol)(?=[ >])")
_TEXT_COLOR = "#1a1a1a"
_LINK_COLOR = "#1a73e8"


def _filter_attribute(tag: str, attribute: str, value: str) -> Optional[str]:
    if attribute == "href":
        return value if _LINK.match(value) else None
    if attribute == "start":
        return value if value.isdigit() and len(value) <= 6 else None
    return None


def sanitize(body_html: Optional[str]) -> str:
    """The body with only the allowed tags and attributes (the allowlist above)."""
    return nh3.clean(
        body_html or "",
        tags=_TAGS,
        clean_content_tags={"script", "style"},
        attributes=_ATTRIBUTES,
        url_schemes={"http", "https"},
        link_rel=None,
        strip_comments=True,
        attribute_filter=_filter_attribute,
    )


def render_email_html(body_html: Optional[str]) -> Optional[str]:
    """The sanitized body with email-safe inline styles (one line per paragraph, as in the plain text), or None
    when nothing readable is left: then the mail goes as plain text, as before."""
    cleaned = sanitize(body_html)
    if not nh3.clean(cleaned, tags=set()).strip():
        return None
    # Only after sanitizing: the allowlist leaves `<p>` and `<a href=` with no other attribute to collide with.
    cleaned = (
        cleaned.replace("<p></p>", "<p><br></p>")
        .replace("<p>", '<p style="margin:0;">')
        .replace("<a href=", f'<a style="color:{_LINK_COLOR};" href=')
    )
    cleaned = _LIST_TAG.sub(r'<\1 style="margin:0;padding-left:24px;"', cleaned)
    return f'<div style="font-family:{firmas.FUENTE};font-size:14px;color:{_TEXT_COLOR};">{cleaned}</div>'
