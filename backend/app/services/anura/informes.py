"""Anura's own reports, read with the calls client of the run that asks (its token, no refresh of their own)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Optional, Protocol

import httpx

from app.services.anura.client import AnuraError


class Lector(Protocol):
    def _get_json(self, what: str, path: str, timeout: Optional[float]) -> Any: ...


def total_llamadas(client: Lector, dia: date, direccion: str, *, timeout: Optional[float] = None) -> int:
    """Anura's count of a Buenos Aires day's calls (`GET /tenants/stats/calls/status`, an array of PieData
    `{name, value}` by status, added up). `direccion`: `all`, `in`, `out` or `internal`."""
    ruta = httpx.URL(
        "/tenants/stats/calls/status",
        params={
            "startDate": f"{dia} 00:00",
            "endDate": f"{dia + timedelta(days=1)} 00:00",
            "direction": direccion,
        },
    )
    body = client._get_json("calls-status", str(ruta), timeout)
    if body is None:
        return 0
    valores = [i.get("value") if isinstance(i, dict) else None for i in body] if isinstance(body, list) else [None]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in valores):
        raise AnuraError("calls-status", kind="InvalidJSON")
    return int(sum(valores))
