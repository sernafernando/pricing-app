"""Request a new offline token when Anura ends the current one (anura-token-automatico). WORKER ONLY.

Anura ends the refresh session about 20 days after it was issued, so Pricing asks for the next one by itself
(`client_credentials` + `offline_access`). Anura also DISABLES the API when that request is repeated, so this is the
only module that sends it, only the `anura.llamadas` handler calls it (never a web process), and its limits live in
`anura_renovacion` (one row), where they survive restarts and deploys:

- one process at a time (an advisory lock held for the whole renewal);
- the attempt is counted as a failure and committed BEFORE the request, so a crash counts too; success clears it;
- at most one request every `ESPERA_ENTRE_PEDIDOS`, whatever its result;
- after `MAX_FALLOS` failures in a row it stops, until a different `ANURA_REFRESH_TOKEN` is loaded by hand.

The new token is stored as `candidato` first and replaces the one in use only after one refresh with it worked; when
that check cannot be made (429, network), the next run repeats the check, not the request. A person is alerted only
when they have to act. Logs carry Anura's error code and description, never a token nor the password.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.anura import AnuraCredencial, AnuraRenovacion
from app.services.anura import credencial
from app.services.anura.client import AnuraError, AnuraTokenError, AnuraTokens, detalle_oauth
from app.services.anura.llamadas import SessionFactory

logger = logging.getLogger(__name__)

ESPERA_ENTRE_PEDIDOS = timedelta(hours=24)
MAX_FALLOS = 2
HORAS_TRANQUILAS = range(2, 5)  # Buenos Aires: 02:00 to 04:59
LOCK_ID = 20270182
CODIGOS_CREDENCIALES = {"invalid_client", "unauthorized_client"}
ART = ZoneInfo("America/Argentina/Buenos_Aires")

RENOVADA = "renovada"  # a new token is in use
YA_RENOVADA = "ya_renovada"  # the stored token is not the refused one: use it
ESPERA = "espera"  # nothing to do now: the daily limit, another process, or a new token not tried yet
FALLO = "fallo"  # this attempt failed
DETENIDA = "detenida"  # too many failures in a row: a person has to act
SOLO_PRODUCCION = "solo_produccion"

ALERTA_CREDENCIALES = (
    "Pricing: Anura no acepta el usuario o la contraseña de la API (o la deshabilitó). Las llamadas nuevas no entran, "
    "o van a dejar de entrar en unos días. Qué hacer: pedirle a Anura que confirme que la API está habilitada y cuáles "
    "son el usuario y la contraseña; si cambiaron, cargarlos en ANURA_CLIENT_ID y ANURA_CLIENT_PASSWORD y reiniciar "
    "Pricing. Pricing vuelve a probar solo, una vez más, a las 24 horas del último intento."
)
ALERTA_DETENIDA = (
    "Pricing: no se pudo renovar el acceso a Anura en 2 intentos seguidos y no se va a insistir, para que Anura no "
    "bloquee la API. Las llamadas nuevas no entran, o van a dejar de entrar en unos días. Qué hacer: pedirle a Anura "
    "un token nuevo de la API (offline), cargarlo en ANURA_REFRESH_TOKEN y reiniciar Pricing. Lo que falte se "
    "recupera solo."
)


@dataclass(frozen=True)
class Resultado:
    estado: str

    @property
    def utilizable(self) -> bool:
        return self.estado in (RENOVADA, YA_RENOVADA)


def _pendiente(estado: Optional[AnuraRenovacion], env_token: Optional[str]) -> bool:
    """A new token is stored and still has to be tried (unless a person loaded another one meanwhile)."""
    return estado is not None and bool(estado.candidato) and estado.origen_env == credencial.huella(env_token)


def renovado_at(db: Session) -> Optional[datetime]:
    """When Pricing last renewed the access by itself, or None."""
    estado = db.get(AnuraRenovacion, 1)
    return estado.renovado_at if estado is not None else None


def toca_adelantar(db: Session, config: Any, now: datetime) -> bool:
    """Whether to renew although the current token works: its session is `ANURA_RENOVAR_DIAS` old and these are the
    quiet hours, or a new token is waiting to be tried (at any hour). An unknown age waits for the refusal."""
    if _pendiente(db.get(AnuraRenovacion, 1), config.ANURA_REFRESH_TOKEN):
        return True
    if now.astimezone(ART).hour not in HORAS_TRANQUILAS:
        return False
    fila = db.get(AnuraCredencial, 1)
    if fila is None or fila.sesion_desde is None or not credencial.en_uso(fila, config.ANURA_REFRESH_TOKEN):
        return False
    return now - fila.sesion_desde >= timedelta(days=config.ANURA_RENOVAR_DIAS)


def renovar(
    session_factory: SessionFactory,
    config: Any,
    *,
    rechazado: Optional[str],
    now: Callable[[], datetime],
    transport: Optional[httpx.BaseTransport],
    alertar: Callable[[str], str],
) -> Resultado:
    """Get a new offline token into use, within the limits. `rechazado` is the refresh token Anura refused, or None
    when renewing ahead. `alertar` sends a message to a person and returns "failed..." when it could not."""
    with session_factory() as candado:
        # Held until this session ends. The limits do not depend on it: the attempt is committed before the request.
        if not candado.scalar(select(func.pg_try_advisory_xact_lock(LOCK_ID))):
            return Resultado(ESPERA)
        estado = _renovar(session_factory, config, rechazado, now, transport)
        if estado in (FALLO, ESPERA, DETENIDA):
            _avisar(session_factory, alertar)
        return Resultado(estado)


def _renovar(
    session_factory: SessionFactory,
    config: Any,
    rechazado: Optional[str],
    now: Callable[[], datetime],
    transport: Optional[httpx.BaseTransport],
) -> str:
    env_token = config.ANURA_REFRESH_TOKEN
    with session_factory() as db:
        vigente = credencial.refresh_vigente(db, env_token)
        if rechazado is not None and vigente and vigente != rechazado:
            return YA_RENOVADA
        estado = db.get(AnuraRenovacion, 1)
        if estado is None:
            estado = AnuraRenovacion(id=1, origen_env=credencial.huella(env_token), fallos_seguidos=0)
            db.add(estado)
        elif estado.origen_env != credencial.huella(env_token):
            # A person loaded another token: the failures of the previous one no longer count. The daily limit does.
            estado.origen_env = credencial.huella(env_token)
            estado.fallos_seguidos = 0
            estado.candidato = estado.candidato_at = estado.error_codigo = estado.alerta = None
        candidato, obtenido_at = estado.candidato, estado.candidato_at
        if not candidato:
            if estado.fallos_seguidos >= MAX_FALLOS:
                db.commit()
                return DETENIDA
            if estado.intento_at is not None and now() - estado.intento_at < ESPERA_ENTRE_PEDIDOS:
                db.commit()
                return ESPERA
            estado.intento_at = now()
            estado.fallos_seguidos += 1
            estado.error_codigo = None
        db.commit()

    if not candidato:
        logger.info("anura: requesting a new offline token")
        try:
            candidato = _pedir_token_offline(config, transport)
        except AnuraError as exc:
            return _fallo(session_factory, "request", exc)
        obtenido_at = now()
        with session_factory() as db:
            estado = db.get(AnuraRenovacion, 1)
            estado.candidato, estado.candidato_at = candidato, obtenido_at
            db.commit()

    rotado: list[str] = []
    try:
        AnuraTokens(
            config.ANURA_TOKEN_URL,
            client_id=config.ANURA_CLIENT_ID,
            client_password=config.ANURA_CLIENT_PASSWORD,
            refresh_token=candidato,
            transport=transport,
            on_rotate=lambda nuevo: rotado.append(nuevo),
        ).access_token()
    except AnuraTokenError as exc:
        return _fallo(session_factory, "check of the new token", exc)
    except AnuraError as exc:
        logger.warning("anura: the new token could not be tried yet (%s); retried next run", exc)
        return ESPERA

    with session_factory() as db:
        credencial.guardar_nuevo(db, env_token, rotado[-1] if rotado else candidato, sesion_desde=obtenido_at)
        estado = db.get(AnuraRenovacion, 1)
        estado.candidato = estado.candidato_at = estado.error_codigo = estado.alerta = None
        estado.fallos_seguidos = 0
        estado.renovado_at = now()
        db.commit()
    logger.info("anura: the access was renewed")
    return RENOVADA


def _fallo(session_factory: SessionFactory, paso: str, exc: AnuraError) -> str:
    """Record why the attempt failed (it was already counted) and drop the new token, if there was one."""
    logger.error("anura: renewal failed, %s: %s", paso, exc.detalle)
    with session_factory() as db:
        estado = db.get(AnuraRenovacion, 1)
        estado.error_codigo = (exc.codigo or str(exc))[:80]
        estado.candidato = estado.candidato_at = None
        db.commit()
    return FALLO


def _avisar(session_factory: SessionFactory, alertar: Callable[[str], str]) -> None:
    """Tell a person, once per situation, when only they can fix it. A message that was not sent is sent next run."""
    with session_factory() as db:
        estado = db.get(AnuraRenovacion, 1)
        if estado.candidato:
            return
        if estado.fallos_seguidos >= MAX_FALLOS:
            alerta, mensaje = "detenida", ALERTA_DETENIDA
        elif estado.fallos_seguidos and estado.error_codigo in CODIGOS_CREDENCIALES:
            alerta, mensaje = "credenciales", ALERTA_CREDENCIALES
        else:
            return
        if estado.alerta == alerta:
            return
    enviado = alertar(mensaje)
    logger.info("anura: owner alert (%s) %s", alerta, enviado)
    if not enviado.startswith("failed"):
        with session_factory() as db:
            db.get(AnuraRenovacion, 1).alerta = alerta
            db.commit()


def _pedir_token_offline(config: Any, transport: Optional[httpx.BaseTransport]) -> str:
    """THE request Anura penalizes when repeated. Only `_renovar` calls it, after committing the attempt."""
    form = {"grant_type": "client_credentials", "scope": "offline_access"}
    auth = (config.ANURA_CLIENT_ID, config.ANURA_CLIENT_PASSWORD)
    try:
        with httpx.Client(transport=transport, timeout=20.0) as http:
            response = http.post(config.ANURA_TOKEN_URL, data=form, auth=auth)
    except httpx.HTTPError as exc:
        raise AnuraError("offline-token", kind=type(exc).__name__) from None
    if response.status_code != 200:
        codigo, descripcion = detalle_oauth(response, (config.ANURA_CLIENT_PASSWORD,))
        raise AnuraError("offline-token", status=response.status_code, codigo=codigo, descripcion=descripcion) from None
    try:
        body = response.json()
    except ValueError:
        body = None
    token = body.get("refresh_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise AnuraError("offline-token", kind="NoRefreshToken") from None
    return token
