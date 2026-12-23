"""Signed, short-lived URLs for the Seriales ML attachment proxies.

The proxies answer <img> tags, which send no login, so the URL is the credential: the logged-in messages endpoints
sign each attachment URL (HMAC-SHA256 over the proxy, its keys and the expiry, with a key derived from SECRET_KEY),
and the proxies serve only a valid, unexpired signature. Every key that goes into the ML resource path must also be a
plain file-like name (`clave_segura`): no '/', '?', '&', '..' or spaces.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from typing import Optional
from urllib.parse import urlencode

from app.core.config import settings

TTL_SEGUNDOS = 30 * 60
PROXY_MENSAJE = "ml-attachment"
PROXY_RECLAMO = "ml-claim-attachment"
_BASE = "/api/seriales"

_CLAVE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")
_CLAIM_ID = re.compile(r"[0-9]{1,20}")


def clave_segura(valor: object) -> bool:
    """A plain attachment name or key: letters, digits, '.', '_', '-', never '..'."""
    return isinstance(valor, str) and _CLAVE.fullmatch(valor) is not None and ".." not in valor


def claim_id_seguro(valor: object) -> bool:
    return isinstance(valor, str) and _CLAIM_ID.fullmatch(valor) is not None


def _clave_hmac() -> bytes:
    # Domain-separated from the JWT signing use of SECRET_KEY.
    return hmac.new(settings.SECRET_KEY.encode(), b"seriales-adjuntos-v1", hashlib.sha256).digest()


def _firma(proxy: str, partes: tuple[str, ...], exp: int) -> str:
    mensaje = "\x1f".join((proxy, *partes, str(exp))).encode()
    return hmac.new(_clave_hmac(), mensaje, hashlib.sha256).hexdigest()


def firmar(proxy: str, partes: tuple[str, ...], ttl: int = TTL_SEGUNDOS) -> tuple[int, str]:
    exp = int(time.time()) + ttl
    return exp, _firma(proxy, partes, exp)


def firma_valida(proxy: str, partes: tuple[str, ...], exp: Optional[int], sig: Optional[str]) -> bool:
    if exp is None or not sig or exp < int(time.time()):
        return False
    return hmac.compare_digest(_firma(proxy, partes, exp), sig)


def url_adjunto_mensaje(clave: object) -> Optional[str]:
    """Signed proxy URL of an order-message attachment; None for an unsafe key."""
    if not clave_segura(clave):
        return None
    exp, sig = firmar(PROXY_MENSAJE, (clave,))
    return f"{_BASE}/{PROXY_MENSAJE}?{urlencode({'id': clave, 'exp': exp, 'sig': sig})}"


def url_adjunto_reclamo(claim_id: object, filename: object) -> Optional[str]:
    """Signed proxy URL of a claim-message attachment; None for an unsafe claim id or file name."""
    claim = str(claim_id)
    if not claim_id_seguro(claim) or not clave_segura(filename):
        return None
    exp, sig = firmar(PROXY_RECLAMO, (claim, filename))
    return f"{_BASE}/{PROXY_RECLAMO}?{urlencode({'claim_id': claim, 'filename': filename, 'exp': exp, 'sig': sig})}"
