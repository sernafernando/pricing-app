"""A GBP web-service login other than the general one (gbp-ws-vendedores S2, S7).

GBP gives each new customer the seller of the cliente base configured for the WS user that creates it, so a customer
is created with the WS user of its seller. The password lives here only in memory, decrypted right before the call:
the repr and str leave it out, so a traceback or a log line never shows it.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CredencialGbp:
    usuario: str
    password: str = field(repr=False)
