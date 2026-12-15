"""Creating a customer from Pricing (cargador-clientes PR3: S2, S3, S7, S10).

Always by document (S3, owner: "No, siempre con documento"): the document is searched first, and a document that
already exists in `odoo_clientes` or in GBP's `tb_customer` is never created again (409 with the existing customers).

The create (S7, owner: "el creador de clientes va a crear en gbp y en odoo, tendrían que tener el mismo número
igual"):
1. Validation (S2: name and document required; address only for shipping; phone and email optional).
2. A per-document advisory lock (Postgres) held by the request's transaction until the local rows are committed, so
   two people creating the same document at once cannot both reach GBP; the second gets 409 `alta_en_curso`.
3. GBP first: it gives the number. Refused -> 502, nothing written. Unknown outcome (`GbpAltaIncierta`) -> one check
   of GBP's recently changed customers by document, through the same `scriptCustomer` + `lastUpdate` read the
   15-minute customer sync uses: exactly one match is taken as the new customer; otherwise 503 `gbp_incierto` and
   nothing is written (never a blind retry, which could create the customer twice in GBP).
4. The `odoo_clientes` row (origin `alta`) and a minimal `tb_customer` mirror, so the card, the WhatsApp link and the
   search see the customer at once; the customer sync later overwrites the mirror with GBP's own data.
5. The Odoo partner with the same number, as the system operator. If that fails, the row stays `pendiente` and the
   `odoo.clientes` worker retries it; GBP is never called again for it.

Logs carry the cust_id and the document type only, never the document, name, phone or email.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import release_connection
from app.models.odoo_cliente import (
    ODOO_CREADO,
    ODOO_PENDIENTE,
    TIPOS_DOCUMENTO,
    DocumentoInvalido,
    OdooCliente,
    normalizar_documento,
)
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_state import TBState
from app.schemas.clientes_alta import AltaClienteIn
from app.services.erp_worker_client import ERPWorkerClient
from app.services.gbp.clientes import (
    PAIS_ARGENTINA,
    TIPO_DOCUMENTO_GBP,
    AltaClienteGbp,
    GbpAltaIncierta,
    GbpAltaRechazada,
    GbpEscrituraDeshabilitada,
    crear_cliente_gbp,
)
from app.services.odoo import clientes as partner
from app.workers.handlers.odoo_sync import _descripcion_error, backoff

logger = logging.getLogger(__name__)

COMP_ID = 1
# tb_fiscal_class.fc_id of Consumidor Final: the default for a DNI (S9a).
CONSUMIDOR_FINAL = 2
MAX_EXISTENTES = 20
NOMBRE_MAX = 100
LARGOS_DOCUMENTO = {"DNI": (7, 8), "CUIT": (11,), "CUIL": (11,)}
# pg_try_advisory_xact_lock(class, hashtext(document)): one create per document at a time.
LOCK_CLASS = 2026_1215
# How far back the unknown-outcome check looks in GBP's changed customers.
VENTANA_RECONCILIACION = timedelta(minutes=15)

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

MENSAJE_ENVIO = "Para envío, calle, localidad, CP y provincia son obligatorios"
MENSAJE_INCIERTO = "No se pudo confirmar el alta en GBP. Esperá unos minutos y buscá el documento antes de reintentar."


class AltaError(Exception):
    """A create that stops: `status` and the `{codigo, detail, ...}` body answered at the root (S10)."""

    def __init__(self, status: int, codigo: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status = status
        self.codigo = codigo
        self.detail = detail
        self.extra = extra

    def cuerpo(self) -> dict[str, Any]:
        return {"codigo": self.codigo, "detail": self.detail, **self.extra}


def _invalido(mensaje: str) -> AltaError:
    return AltaError(400, "datos_invalidos", mensaje)


@dataclass(frozen=True)
class AltaValida:
    """A create request that passed every rule: trimmed text, normalized document, the catalog descriptions."""

    documento_tipo: str
    documento: str
    nombre: str
    condicion_fiscal_id: int
    condicion_fiscal: Optional[str]
    direccion: Optional[str]
    localidad: Optional[str]
    codigo_postal: Optional[str]
    provincia_id: Optional[int]
    provincia: Optional[str]
    telefono: Optional[str]
    email: Optional[str]


# --- read side ---------------------------------------------------------------------------------------------------


def opciones(db: Session) -> dict[str, Any]:
    """What the create form offers (S10)."""
    condiciones = db.query(TBFiscalClass.fc_id, TBFiscalClass.fc_desc).order_by(TBFiscalClass.fc_id).all()
    provincias = (
        db.query(TBState.state_id, TBState.state_desc)
        .filter(TBState.country_id == PAIS_ARGENTINA)
        .order_by(TBState.state_desc)
        .all()
    )
    return {
        "tipos_documento": list(TIPOS_DOCUMENTO),
        "condiciones_fiscales": [{"fc_id": c.fc_id, "fc_desc": c.fc_desc} for c in condiciones],
        "provincias": [{"state_id": p.state_id, "state_desc": p.state_desc} for p in provincias],
        "condicion_fiscal_dni": CONSUMIDOR_FINAL,
        "habilitada": bool(settings.GBP_ALTA_CLIENTES_HABILITADA),
    }


def _solo_digitos(db: Session, columna: Any) -> Any:
    """The column with every non-digit removed, in SQL. SQLite (unit tests) has no regexp_replace: the separators a
    document is typed with are removed instead."""
    if db.get_bind().dialect.name == "postgresql":
        return func.regexp_replace(columna, "[^0-9]", "", "g")
    for separador in ("-", ".", " ", "/"):
        columna = func.replace(columna, separador, "")
    return columna


def buscar(db: Session, documento: str) -> list[dict[str, Any]]:
    """Customers whose document is exactly these digits, in Pricing and in GBP's mirror, one per cust_id (Pricing's
    name first), lowest id first, at most `MAX_EXISTENTES`. Raises `DocumentoInvalido` without digits."""
    normalizado = normalizar_documento(documento)
    encontrados: dict[int, dict[str, Any]] = {}
    pricing = (
        db.query(OdooCliente.pricing_cust_id, OdooCliente.nombre)
        .filter(OdooCliente.documento == normalizado)
        .order_by(OdooCliente.pricing_cust_id)
        .limit(MAX_EXISTENTES)
    )
    for cust_id, nombre in pricing:
        encontrados[int(cust_id)] = {"cust_id": int(cust_id), "nombre": nombre, "documento": normalizado}
    gbp = (
        db.query(TBCustomer.cust_id, TBCustomer.cust_name)
        .filter(TBCustomer.comp_id == COMP_ID, _solo_digitos(db, TBCustomer.cust_taxnumber) == normalizado)
        .order_by(TBCustomer.cust_id)
        .limit(MAX_EXISTENTES)
    )
    for cust_id, nombre in gbp:
        encontrados.setdefault(int(cust_id), {"cust_id": int(cust_id), "nombre": nombre, "documento": normalizado})
    return [encontrados[c] for c in sorted(encontrados)][:MAX_EXISTENTES]


# --- validation --------------------------------------------------------------------------------------------------


def _texto(valor: Optional[str]) -> Optional[str]:
    limpio = (valor or "").strip()
    return limpio or None


def _descripcion(valor: Optional[str], largo: int) -> Optional[str]:
    """A catalog description cut to the `odoo_clientes` column."""
    return (valor or "")[:largo] or None


def validar(db: Session, datos: AltaClienteIn) -> AltaValida:
    """S2 + S10 rules; raises `AltaError` 400 with the first broken rule."""
    nombre = _texto(datos.nombre)
    if nombre is None:
        raise _invalido("El nombre es obligatorio.")
    if len(nombre) > NOMBRE_MAX:
        raise _invalido(f"El nombre puede tener hasta {NOMBRE_MAX} caracteres.")

    tipo = (datos.documento_tipo or "").strip().upper()
    if tipo not in LARGOS_DOCUMENTO:
        raise _invalido("El tipo de documento tiene que ser DNI, CUIT o CUIL.")
    try:
        documento = normalizar_documento(datos.documento)
    except DocumentoInvalido as error:
        raise _invalido(str(error)) from error
    # ASCII digits only: GBP takes nothing else (the GBP adapter refuses other scripts' digits).
    if not re.fullmatch(r"[0-9]+", documento):
        raise _invalido("El documento tiene que tener números.")
    if len(documento) not in LARGOS_DOCUMENTO[tipo]:
        largos = " u ".join(str(n) for n in LARGOS_DOCUMENTO[tipo])
        raise _invalido(f"El {tipo} tiene que tener {largos} dígitos.")

    if datos.condicion_fiscal_id is None:
        raise _invalido("La condición fiscal es obligatoria.")
    condicion = db.get(TBFiscalClass, datos.condicion_fiscal_id)
    if condicion is None:
        raise _invalido("La condición fiscal no existe.")

    direccion, localidad, codigo_postal = _texto(datos.direccion), _texto(datos.localidad), _texto(datos.codigo_postal)
    if datos.para_envio and not (direccion and localidad and codigo_postal and datos.provincia_id is not None):
        raise _invalido(MENSAJE_ENVIO)
    provincia = None
    if datos.provincia_id is not None:
        provincia = db.get(TBState, (PAIS_ARGENTINA, datos.provincia_id))
        if provincia is None:
            raise _invalido("La provincia no existe.")

    email = _texto(datos.email)
    if email is not None and (len(email) > 255 or not _EMAIL.fullmatch(email)):
        raise _invalido("El email no es válido.")

    return AltaValida(
        documento_tipo=tipo,
        documento=documento,
        nombre=nombre,
        condicion_fiscal_id=condicion.fc_id,
        condicion_fiscal=_descripcion(condicion.fc_desc, 30),
        direccion=direccion,
        localidad=localidad,
        codigo_postal=codigo_postal,
        provincia_id=datos.provincia_id,
        provincia=_descripcion(provincia.state_desc, 100) if provincia is not None else None,
        telefono=_texto(datos.telefono),
        email=email,
    )


# --- create ------------------------------------------------------------------------------------------------------


def tomar_bloqueo(db: Session, documento: str) -> bool:
    """The per-document transaction lock (Postgres); False when another create of that document holds it. The lock
    lasts until the transaction ends, through the GBP call, so the pool's idle-in-transaction kill is turned off for
    this transaction only. Not Postgres (SQLite unit tests): no other process to exclude."""
    if db.get_bind().dialect.name != "postgresql":
        return True
    db.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
    return bool(
        db.execute(
            text("SELECT pg_try_advisory_xact_lock(:clase, hashtext(:documento))"),
            {"clase": LOCK_CLASS, "documento": documento},
        ).scalar()
    )


async def _reconciliar_gbp(documento: str) -> Optional[int]:
    """The cust_id of the ONE GBP customer with this document changed in the last `VENTANA_RECONCILIACION`, through
    the customer sync's `scriptCustomer` + `lastUpdate` read; None when there is none, several, or the read fails."""
    desde = (datetime.now() - VENTANA_RECONCILIACION).strftime("%Y-%m-%d %H:%M:%S")
    try:
        filas = await ERPWorkerClient()._fetch("scriptCustomer", {"lastUpdate": desde})
    except Exception as error:  # noqa: BLE001 - any failure means "not confirmed"
        logger.warning("clientes.alta: GBP check after an unknown outcome failed (%s)", type(error).__name__)
        return None
    encontrados: set[int] = set()
    for fila in filas if isinstance(filas, list) else []:
        if not isinstance(fila, dict) or fila.get("cust_id") in (None, ""):
            continue
        try:
            if normalizar_documento(str(fila.get("cust_taxNumber") or "")) == documento:
                encontrados.add(int(fila["cust_id"]))
        except (DocumentoInvalido, TypeError, ValueError):
            continue
    if len(encontrados) != 1:
        logger.warning("clientes.alta: GBP check after an unknown outcome found %s matches", len(encontrados))
        return None
    return encontrados.pop()


async def _crear_en_gbp(db: Session, alta: AltaValida) -> int:
    try:
        return await crear_cliente_gbp(
            AltaClienteGbp(
                nombre=alta.nombre,
                documento_tipo=alta.documento_tipo,
                documento=alta.documento,
                condicion_fiscal_id=alta.condicion_fiscal_id,
                provincia_id=alta.provincia_id,
                direccion=alta.direccion,
                localidad=alta.localidad,
                codigo_postal=alta.codigo_postal,
                email=alta.email,
                telefono=alta.telefono,
            )
        )
    except GbpEscrituraDeshabilitada as error:
        raise _deshabilitada() from error
    except GbpAltaRechazada as error:
        logger.warning("clientes.alta: GBP refused (type %s, code %s)", alta.documento_tipo, error.codigo)
        raise AltaError(502, "gbp_rechazo", "GBP rechazó el alta del cliente. No se creó nada.") from error
    except GbpAltaIncierta as error:
        cust_id = await _reconciliar_gbp(alta.documento)
        # A number Pricing already holds is another customer, never this one.
        if cust_id is None or db.get(OdooCliente, cust_id) is not None:
            raise AltaError(503, "gbp_incierto", MENSAJE_INCIERTO) from error
        logger.info(
            "clientes.alta: unknown GBP outcome confirmed as cust_id %s (type %s)", cust_id, alta.documento_tipo
        )
        return cust_id


def _deshabilitada() -> AltaError:
    return AltaError(503, "alta_deshabilitada", "El alta de clientes en GBP está deshabilitada.")


def _guardar(db: Session, alta: AltaValida, cust_id: int, usuario_id: int) -> OdooCliente:
    """The Pricing row and the `tb_customer` mirror, committed (which also ends the per-document lock)."""
    fila = OdooCliente.desde_gbp(
        cust_id,
        origen="alta",
        creado_por_usuario_id=usuario_id,
        nombre=alta.nombre,
        documento_tipo=alta.documento_tipo,
        documento=alta.documento,
        email=alta.email,
        telefono=alta.telefono,
        direccion=alta.direccion,
        localidad=alta.localidad,
        codigo_postal=alta.codigo_postal,
        provincia=alta.provincia,
        condicion_fiscal=alta.condicion_fiscal,
        # Not due for the worker while this request is still making the Odoo partner.
        odoo_proximo_intento_el=datetime.now(timezone.utc) + backoff(1),
    )
    db.add(fila)
    if db.get(TBCustomer, (COMP_ID, cust_id)) is None:
        db.add(
            TBCustomer(
                comp_id=COMP_ID,
                cust_id=cust_id,
                cust_name=alta.nombre,
                cust_taxnumber=alta.documento,
                tnt_id=TIPO_DOCUMENTO_GBP[alta.documento_tipo],
                fc_id=alta.condicion_fiscal_id,
                cust_address=alta.direccion,
                cust_city=alta.localidad,
                cust_zip=alta.codigo_postal,
                state_id=alta.provincia_id,
                country_id=PAIS_ARGENTINA,
                cust_email=alta.email,
                cust_cellphone=alta.telefono,
                cust_inactive=False,
                cust_cd=datetime.now(),
            )
        )
    try:
        # Keeps the loaded values usable without a reload, so no transaction is open during the Odoo call.
        release_connection(db)
    except SQLAlchemyError as error:
        db.rollback()
        logger.error(
            "clientes.alta: cust_id %s created in GBP but not saved in Pricing (%s)", cust_id, type(error).__name__
        )
        raise AltaError(
            500,
            "registro_local_fallido",
            f"El cliente se creó en GBP con el número {cust_id}, pero no se pudo guardar en Pricing. "
            "No lo vuelvas a crear: va a aparecer al buscar el documento en unos minutos.",
        ) from error
    return fila


async def _crear_en_odoo(db: Session, fila: OdooCliente) -> str:
    """The Odoo partner with the same number; on any failure the row stays pending for the worker."""
    cust_id = fila.pricing_cust_id
    try:
        partner_id = await run_in_threadpool(partner.asegurar_partner, partner.valores_partner(fila))
    except Exception as error:  # noqa: BLE001 - any failure leaves the row pending, never fails the create
        return _pendiente(db, fila, error)
    fila.marcar_odoo_creado(partner_id)
    try:
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        return _pendiente(db, db.get(OdooCliente, cust_id), error)
    return ODOO_CREADO


def _pendiente(db: Session, fila: Optional[OdooCliente], error: Exception) -> str:
    """Record the failed Odoo attempt and wake the worker. If even that cannot be saved, the row is still pending
    (due once its first backoff passes), so the worker retries it anyway."""
    if fila is None:
        return ODOO_PENDIENTE
    logger.warning(
        "clientes.alta: cust_id %s Odoo partner pending (%s)", fila.pricing_cust_id, _descripcion_error(error)
    )
    partner.registrar_fallo(fila, error)
    partner.notificar(db)
    try:
        db.commit()
    except SQLAlchemyError as fallo:
        db.rollback()
        logger.error("clientes.alta: Odoo failure of a new customer not recorded (%s)", type(fallo).__name__)
    return ODOO_PENDIENTE


async def crear(db: Session, datos: AltaClienteIn, usuario_id: int) -> dict[str, Any]:
    """The whole create (module docstring). Raises `AltaError` for every answer but 201."""
    alta = validar(db, datos)
    if not tomar_bloqueo(db, alta.documento):
        raise AltaError(409, "alta_en_curso", "Otro usuario está dando de alta este documento")
    existentes = buscar(db, alta.documento)
    if existentes:
        raise AltaError(409, "documento_existente", "Ya existe un cliente con ese documento", existentes=existentes)
    if not settings.GBP_ALTA_CLIENTES_HABILITADA:
        raise _deshabilitada()

    cust_id = await _crear_en_gbp(db, alta)
    fila = _guardar(db, alta, cust_id, usuario_id)
    odoo_estado = await _crear_en_odoo(db, fila)
    logger.info("clientes.alta: created cust_id %s (type %s), Odoo %s", cust_id, alta.documento_tipo, odoo_estado)
    return {"cust_id": cust_id, "nombre": alta.nombre, "documento": alta.documento, "odoo_estado": odoo_estado}
