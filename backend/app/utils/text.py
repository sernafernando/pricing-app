"""Text normalization helpers for ERP-sourced strings."""

import html
from typing import Optional


def decode_html_entities(value: Optional[str]) -> Optional[str]:
    """Decode HTML entities in ERP text fields (e.g. ``&AMP;`` -> ``&``).

    The ERP mirror stores some free-text fields HTML-encoded (and uppercased),
    so values arrive as ``BLACK &AMP; DECKER``. ``html.unescape`` decodes both
    the canonical lowercase entities (``&amp;``) and the HTML5 legacy uppercase
    variants (``&AMP;``, ``&LT;``, ``&GT;``, ``&QUOT;``), and is idempotent on
    already-clean text.

    Returns the value unchanged when it is ``None`` or not a string.
    """
    if not isinstance(value, str):
        return value
    return html.unescape(value)


# The escape character `like_contains` patterns use: pass it as `.like(pattern, escape=LIKE_ESCAPE)`.
LIKE_ESCAPE = "\\"


def like_contains(texto: str) -> str:
    """A `LIKE` pattern finding `texto` anywhere, its `%` and `_` (and the escape itself) taken literally.

    Typed text goes inside `%...%`: unescaped, "100%" would also find "1000" and "A_B" would find "AXB". Pair it
    with `escape=LIKE_ESCAPE`.
    """
    return f"%{like_literal(texto)}%"


def like_literal(texto: str) -> str:
    """`texto` for a `LIKE` pattern, its `%` and `_` (and the escape itself) taken literally: the caller adds its own
    wildcards (`f"%{like_literal(x)}"` ends with `x`). Pair it with `escape=LIKE_ESCAPE`."""
    return texto.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", "\\%").replace("_", "\\_")
