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


# What `clean_code` (and `trim(column, CODE_EDGES)` in a query, valid in Postgres and SQLite) takes off the edges: every
# space, tab and line break, the no-break space and the invisible characters `str.strip()` leaves (zero-width space and
# joiners, word joiner, byte order mark).
CODE_EDGES = (
    " \t\n\r\f\v\x85\xa0\u1680\u180e"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d"
    "\u2028\u2029\u202f\u205f\u2060\u3000\ufeff"
)


def clean_code(value: Optional[str]) -> Optional[str]:
    """A product code (GBP keeps the EAN there) without spaces or invisible characters at its start and end.

    GBP's SQL Server ignores the spaces at the end when it compares, Postgres does not: stored as they come, a scan or a
    SKU match misses the product. The middle is never touched ("ABC-100 BK" is one code). Returns the value unchanged
    when it is ``None`` or not a string.
    """
    if not isinstance(value, str):
        return value
    return value.strip(CODE_EDGES)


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
