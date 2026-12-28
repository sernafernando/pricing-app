"""Mercado Pago's API, only what the transfers need: the received ones, and the releases report.

The token is ml-webhook's (it alone refreshes it); here it is only read, never logged. The host is fixed. The one
POST creates a releases report: nothing here can touch the reports' configuration nor their schedule.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Callable

import httpx

from app.core.config import settings
from app.services.ml_api_client import _load_token_from_mlwebhook

BASE_URL = "https://api.mercadopago.com"
INFORMES = "/v1/account/release_report"
PAGOS = "/v1/payments/search"
RECIBIDA = "account_fund"  # a deposit by CVU; `money_transfer` is ML's bonuses (gbs, 28/12)
PAGINA = 50
MAX_PAGINAS = 40
MAX_ARCHIVO = 60 * 1024 * 1024
TIMEOUT = httpx.Timeout(60.0, connect=10.0)
# With its extension: a name like "config" would be another route of the same path.
_ARCHIVO = re.compile(r"[\w.\-]{1,200}\.(csv|xlsx)", re.ASCII | re.IGNORECASE)
_ESTADO = re.compile(r"[a-z_]{1,20}")

TRANSPORTE: httpx.BaseTransport | None = None  # tests


class MpError(Exception):
    """A plain reason, fit for the user: never the token, a name nor Mercado Pago's own text."""


class MpNoEsta(MpError):
    """404: Mercado Pago does not have what was asked for."""


class MpSinRespuesta(MpError):
    """The call may or may not have been done: a POST is never repeated blindly after this."""


class MpEspera(MpSinRespuesta):
    """Too many calls (429): it was not done, and it is worth trying again later."""


def estado_tarea(tarea: dict[str, Any]) -> str | None:
    """Its state, only if it is a plain word."""
    estado = str(tarea.get("status")).lower() if tarea.get("status") else ""
    return estado if _ESTADO.fullmatch(estado) else None


def iso_utc(momento: datetime) -> str:
    return momento.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class MpCliente:
    def __init__(self, cargar_token: Callable[[], dict | None] | None = None) -> None:
        self._cargar_token = cargar_token or _load_token_from_mlwebhook
        self._http = httpx.Client(base_url=BASE_URL, timeout=TIMEOUT, transport=TRANSPORTE, follow_redirects=False)

    def __enter__(self) -> "MpCliente":
        return self

    def __exit__(self, *_exc: object) -> None:
        self._http.close()

    # ---------------------------------------------------------------- calls

    def _cabeceras(self) -> dict[str, str]:
        datos = self._cargar_token()
        if not datos or not datos.get("access_token"):
            raise MpError("No hay acceso a Mercado Pago en este momento")
        return {"Authorization": f"Bearer {datos['access_token']}", "Accept": "*/*"}

    def _leer(self, metodo: str, ruta: str, **kwargs: Any) -> httpx.Response:
        """The whole answer, but never more than MAX_ARCHIVO in memory."""
        with self._http.stream(metodo, ruta, headers=self._cabeceras(), **kwargs) as respuesta:
            partes, bajado = [], 0
            for parte in respuesta.iter_bytes():
                bajado += len(parte)
                if bajado > MAX_ARCHIVO:
                    raise MpError("El informe es demasiado grande: pedí menos días")
                partes.append(parte)
        return httpx.Response(respuesta.status_code, content=b"".join(partes))

    def _pedir(self, metodo: str, ruta: str, **kwargs: Any) -> httpx.Response:
        if not settings.ML_USER_ID:
            raise MpError("Falta configurar la cuenta de Mercado Pago")
        try:
            respuesta = self._leer(metodo, ruta, **kwargs)
            if respuesta.status_code == 401:  # ml-webhook may have just refreshed it
                respuesta = self._leer(metodo, ruta, **kwargs)
        except httpx.HTTPError as exc:
            raise MpSinRespuesta("Mercado Pago no respondió") from exc
        if respuesta.status_code >= 500:
            raise MpSinRespuesta(f"Mercado Pago falló (HTTP {respuesta.status_code})")
        if respuesta.status_code == 429:
            raise MpEspera("Mercado Pago pidió esperar (HTTP 429)")
        if respuesta.status_code == 404:
            raise MpNoEsta("Mercado Pago rechazó la consulta (HTTP 404)")
        if respuesta.status_code >= 300:
            raise MpError(f"Mercado Pago rechazó la consulta (HTTP {respuesta.status_code})")
        return respuesta

    def _json(self, ruta: str, params: dict[str, Any] | None = None) -> Any:
        try:
            return self._pedir("GET", ruta, params=params).json()
        except ValueError as exc:
            raise MpError("Mercado Pago contestó algo que no se pudo leer") from exc

    @staticmethod
    def _verificar_cuenta(usuario: Any) -> None:
        if usuario is not None and str(usuario) != str(settings.ML_USER_ID):
            raise MpError("Mercado Pago contestó con datos de otra cuenta")

    # ---------------------------------------------------------------- received

    def recibidas(self, desde: datetime, hasta: datetime) -> list[dict[str, Any]]:
        """Every deposit by transfer created between both instants. The filter by type is not in Mercado Pago's
        documentation, so each row's own type is checked."""
        filas: dict[str, dict[str, Any]] = {}
        for pagina in range(MAX_PAGINAS):
            datos = self._json(
                PAGOS,
                {
                    "operation_type": RECIBIDA,
                    "range": "date_created",
                    "begin_date": desde.isoformat(timespec="milliseconds"),
                    "end_date": hasta.isoformat(timespec="milliseconds"),
                    "sort": "date_created",
                    "criteria": "asc",
                    "limit": PAGINA,
                    "offset": pagina * PAGINA,
                },
            )
            if not isinstance(datos, dict) or not isinstance(datos.get("results"), list):
                raise MpError("Mercado Pago contestó algo que no se pudo leer")
            for pago in datos["results"]:
                if pago.get("operation_type") != RECIBIDA:
                    raise MpError("Mercado Pago mezcló las transferencias con otras operaciones")
                self._verificar_cuenta(pago.get("collector_id"))
                if not pago.get("id"):
                    raise MpError("Mercado Pago contestó algo que no se pudo leer")
                filas[str(pago["id"])] = pago
            total = (datos.get("paging") or {}).get("total")
            if len(datos["results"]) < PAGINA or (total is not None and (pagina + 1) * PAGINA >= total):
                return list(filas.values())
        raise MpError("Hay demasiadas transferencias en esas fechas: pedí menos días")

    # ---------------------------------------------------------------- the releases report

    def informes(self) -> list[dict[str, Any]]:
        datos = self._json(f"{INFORMES}/list")
        if not isinstance(datos, list):
            raise MpError("Mercado Pago contestó algo que no se pudo leer")
        for informe in datos:
            self._verificar_cuenta(informe.get("user_id"))
        return datos

    def crear_informe(self, desde: datetime, hasta: datetime) -> tuple[int | None, str | None]:
        """Asks for one report of those instants; the id and state of the task Mercado Pago opens for it. It is
        already asked: an answer that cannot be read is no error. 203 = accepted but not created."""
        respuesta = self._pedir("POST", INFORMES, json={"begin_date": iso_utc(desde), "end_date": iso_utc(hasta)})
        if respuesta.status_code == 203:
            raise MpError("Mercado Pago no pudo crear el informe")
        try:
            tarea = respuesta.json()
        except ValueError:
            tarea = None
        if not isinstance(tarea, dict) or type(tarea.get("id")) is not int:
            return None, None
        return tarea["id"], estado_tarea(tarea)

    def tarea(self, tarea_id: int) -> dict[str, Any]:
        datos = self._json(f"{INFORMES}/task/{int(tarea_id)}")
        if not isinstance(datos, dict):
            raise MpError("Mercado Pago contestó algo que no se pudo leer")
        self._verificar_cuenta(datos.get("user_id"))
        return datos

    def bajar(self, archivo: str) -> bytes:
        if not _ARCHIVO.fullmatch(archivo) or ".." in archivo:
            raise MpError("Mercado Pago dio un nombre de archivo inesperado")
        return self._pedir("GET", f"{INFORMES}/{archivo}").content
