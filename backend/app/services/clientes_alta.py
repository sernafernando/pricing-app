"""Creating a customer from Pricing (cargador-clientes PR3: S2, S3, S7, S10).

Always by document (S3, owner: "No, siempre con documento"): the document is searched first, and a document that
already exists in `odoo_clientes` or in GBP's `tb_customer` is never created again (409 with the existing customers).

The create (S7, owner: "el creador de clientes va a crear en gbp y en odoo, tendrían que tener el mismo número
igual"):
1. Validation (S2: name and document required; address only for shipping; phone and email optional), then the
   seller. GBP has no seller parameter: the new customer takes the seller of the cliente base of the web-service user
   that creates it, and the create logs in as the general WS user, whose cliente base gives "Pricing" (owner 17/12:
   "cuando pasemos el pedido ponemos el vendedor correcto"). The REAL seller is kept in Pricing (`cliente_vendedor`,
   owner: "hay que guardar igual el vendedor en pricing correspondiente a ese client"), for the order to use. A
   creator with a seller of their own (`usuarios.sm_id`) and without `clientes.asignar_vendedor` always gets theirs;
   anyone else picks an enabled person, by default their own.
2. The document is claimed: a `clientes_altas_en_curso` row, inserted and committed in a short transaction (S12: no
   lock, transaction or connection is held through the GBP call). A fresh claim of the same document answers 409
   `alta_en_curso`; an `incierto` one, or an `en_curso` one older than `CLAIM_VENCIDO` (a request that died, which
   may have created the customer), answers 409 `alta_por_confirmar`. The claim comes BEFORE the duplicate search, so
   no request can pass the search between another one's GBP success and its local commit.
3. The duplicate search and the GBP write flag; either stop releases the claim. The connection is then released.
4. GBP first: it gives the number. Refused -> 502, the claim released, nothing written. Unknown outcome
   (`GbpAltaIncierta`) -> one LIVE check of GBP's recently changed customers by document (`_reconciliar_gbp`, the
   same `scriptCustomer` + `lastUpdate` read the customer sync uses, never the local copy): exactly one match that
   Pricing does not hold yet (`confirmable`), is taken as the new customer; otherwise the claim stays `incierto` and the answer is 503
   `gbp_incierto` (S11). New creates of that document are then refused until the `odoo.clientes` worker confirms it
   by the same live read: it saves the customer, or releases the document once GBP shows nothing for
   `PLAZO_AUSENCIA`. Never a blind retry, which could create the customer twice in GBP.
5. The `odoo_clientes` row (origin `alta`), the customer's real seller (`cliente_vendedor`) and a minimal
   `tb_customer` mirror, committed together with the claim's deletion (`agregar_cliente`, shared with the worker), so
   the card, the WhatsApp link and the search see the customer at once; the customer sync later overwrites the mirror
   with GBP's own data (its seller "Pricing" included; the card shows Pricing's).
6. The Odoo partner with the same number, as the system operator or, with `own_key` on, as who creates it: without a
   valid key of their own they are refused before 1, with nothing written. If that fails, the row stays `pendiente` and the
   `odoo.clientes` worker retries it; GBP is never called again for it.

7. A create started from a WhatsApp chat (`whatsapp_chat_id`) links that chat to the new customer in the commit of 5
   (`services/whatsapp_alta.vincular_chat`). The claim keeps the chat, so a create that ends later links it too. Only one
   create at a time per number: 2 is refused, before GBP, with 409 `chat_ya_vinculado` or `chat_con_alta_pendiente`
   (`_exigir_chat_libre`). The claim's deletion frees the number, as it frees the document.

A claim nobody could settle is resolved by a person from the screen (`services/clientes_alta_pendiente`).

Logs carry the cust_id and the document type only, never the document, name, phone or email.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import release_connection
from app.models.cliente_contacto import ClienteVendedor
from app.models.odoo_cliente import (
    ALTA_EN_CURSO,
    ALTA_INCIERTA,
    ODOO_CREADO,
    ODOO_PENDIENTE,
    TIPOS_DOCUMENTO,
    AltaClienteEnCurso,
    DocumentoInvalido,
    OdooCliente,
    normalizar_documento,
)
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_state import TBState
from app.models.usuario import Usuario
from app.schemas.clientes_alta import AltaClienteIn
from app.services import cliente_contacto, whatsapp_accesos, whatsapp_alta, whatsapp_bandeja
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
from app.services.gbp.lectura import filas_con_id
from app.services.odoo import clientes as partner
from app.services.odoo import own_key
from app.services.odoo.credenciales import renovar_clave
from app.services.permisos_service import PermisosService
from app.workers.handlers.odoo_sync import _descripcion_error, backoff

logger = logging.getLogger(__name__)

COMP_ID = 1
# tb_fiscal_class.fc_id of Consumidor Final: the default for a DNI (S9a).
CONSUMIDOR_FINAL = 2
MAX_EXISTENTES = 20
NOMBRE_MAX = 100
# Free text and the length of its `odoo_clientes` column (`tb_customer` has the same ones): a longer value would be
# created in GBP and then fail to be saved here (review #2829 R5-2).
LARGOS = {
    campo: OdooCliente.__table__.c[campo].type.length
    for campo in ("direccion", "localidad", "codigo_postal", "telefono")
}
ETIQUETAS_LARGOS = {
    "direccion": "La dirección",
    "localidad": "La localidad",
    "codigo_postal": "El código postal",
    "telefono": "El teléfono",
}
LARGOS_DOCUMENTO = {"DNI": (7, 8), "CUIT": (11,), "CUIL": (11,)}
# How far before the claim the unknown-outcome check looks in GBP's changed customers. GBP filters `lastUpdate` on
# its own clock and timezone: a full day of margin means a skew between the servers can never hide a customer GBP did
# create (and so never release its document for a duplicate). The matches are then filtered by document here.
VENTANA_RECONCILIACION = timedelta(days=1)
# An `en_curso` claim older than this belongs to a request that died: it may have created the customer, so it is
# confirmed by the worker, never released blindly.
CLAIM_VENCIDO = timedelta(minutes=10)
# With no match in GBP this long after the claim, the customer was not created: the document can be created again.
PLAZO_AUSENCIA = timedelta(minutes=30)

# Where a claim's `datos` keeps the number GBP gave, next to the `AltaValida` fields.
CLAVE_NUMERO_GBP = "gbp_cust_id"
# And the WhatsApp chat the create started from, to link it whenever the create ends.
CLAVE_CHAT = whatsapp_alta.CLAVE_CHAT

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

MENSAJE_ENVIO = "Para envío, calle, localidad, CP y provincia son obligatorios"
MENSAJE_INCIERTO = (
    "No se pudo confirmar el alta en GBP. Se va a verificar automáticamente: no la repitas. "
    "Buscá el documento en unos minutos."
)
MENSAJE_EN_CURSO = "Otro usuario está dando de alta este documento"
MENSAJE_POR_CONFIRMAR = "Se está confirmando en GBP un alta anterior de este documento. Probá de nuevo en unos minutos."
MENSAJE_CHAT_CON_ALTA = "Ya se está creando el cliente de este chat. No se creó otro."
MENSAJE_CHAT_VINCULADO = "Este chat ya está vinculado a un cliente. No se creó otro."
PERMISO_ASIGNAR_VENDEDOR = "clientes.asignar_vendedor"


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
    # The customer's real seller, kept in Pricing. Defaulted: a claim saved before sellers has none.
    sm_id: Optional[int] = None


# --- read side ---------------------------------------------------------------------------------------------------


def _puede_asignar(db: Session, usuario: Usuario) -> bool:
    return PermisosService(db).tiene_permiso(usuario, PERMISO_ASIGNAR_VENDEDOR)


def vendedor_forzado(db: Session, usuario: Usuario) -> Optional[int]:
    """The only seller this user may use: their own, unless they may assign others. None: any."""
    return None if usuario.sm_id is None or _puede_asignar(db, usuario) else usuario.sm_id


def opciones_vendedor(db: Session, usuario: Usuario) -> dict[str, Any]:
    """The seller part of a form (this one, and the entry of ventas por fuera): every enabled person by name (the choices
    of the card's seller), the creator's default, and whether they may change it. A forced own seller is shown even when
    it is not a choice."""
    asignables = cliente_contacto.vendedores_asignables(db)
    propio = usuario.sm_id
    editable = vendedor_forzado(db, usuario) is None
    vendedores = [{"sm_id": sm_id, "nombre": nombre} for sm_id, nombre in asignables]
    vendedor = None
    if propio is not None and (not editable or propio in dict(asignables)):
        vendedor = {"sm_id": propio, "nombre": cliente_contacto.nombres_vendedores(db, [propio]).get(propio)}
    return {"vendedores": vendedores, "vendedor": vendedor, "vendedor_editable": editable}


def opciones(db: Session, usuario: Usuario) -> dict[str, Any]:
    """What the create form offers (S10), with the seller choice of this creator."""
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
        "largos": {"nombre": NOMBRE_MAX, **LARGOS},
        "access_problem": _access_problem(db, usuario),
        **opciones_vendedor(db, usuario),
    }


_NEEDS_KEY = "Para crear clientes necesitás tu clave de Odoo, así quedan a tu nombre."
_KEY_PROBLEMS = {
    "no_key": f"{_NEEDS_KEY} Ahora no tenés una activa.",
    "no_permission": (
        f"{_NEEDS_KEY} La da el permiso Calendario y tareas de Odoo, que no tenés: pedíselo a un administrador."
    ),
    "not_configured": f"{_NEEDS_KEY} La conexión con Odoo no está configurada: avisale a un administrador.",
}


def _access_problem(db: Session, usuario: Usuario) -> Optional[dict[str, str]]:
    """What stops this person from creating customers with their own Odoo key, or None."""
    problem = own_key.problem(db, usuario)
    return {"problem": problem, "message": _KEY_PROBLEMS[problem]} if problem else None


def require_odoo_key(db: Session, usuario: Usuario) -> None:
    if missing := _access_problem(db, usuario):
        status = 503 if missing["problem"] == "not_configured" else 403
        raise AltaError(status, "sin_clave_odoo", missing["message"], problem=missing["problem"])


def get_odoo_key(db: Session, usuario: Usuario) -> None:
    """Issue this person's Odoo key now, if they may have one and have none that works. Commits. Raises `AltaError`."""
    if own_key.problem(db, usuario) == "no_key" and not renovar_clave(db, usuario):
        raise AltaError(
            503,
            "clave_odoo_no_emitida",
            "No se pudo activar tu clave de Odoo ahora. Se sigue intentando solo: probá de nuevo en unos minutos.",
        )
    require_odoo_key(db, usuario)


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

    textos = {campo: _texto(getattr(datos, campo)) for campo in LARGOS}
    for campo, largo in LARGOS.items():
        if len(textos[campo] or "") > largo:
            raise _invalido(f"{ETIQUETAS_LARGOS[campo]} puede tener hasta {largo} caracteres.")
    direccion, localidad, codigo_postal = textos["direccion"], textos["localidad"], textos["codigo_postal"]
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
        telefono=textos["telefono"],
        email=email,
    )


def elegir_vendedor(db: Session, usuario: Usuario, pedido: Optional[int]) -> int:
    """The customer's real seller, kept in Pricing. A creator with a seller of their own and without
    `clientes.asignar_vendedor` always gets theirs (403 for another); anyone else picks an enabled person, by default
    their own (400 without one, or for a disabled or unknown one)."""
    propio = usuario.sm_id
    if vendedor_forzado(db, usuario) is not None:
        if pedido is not None and pedido != propio:
            raise AltaError(403, "vendedor_no_permitido", "Solo podés crear clientes con tu propio vendedor.")
        return propio
    elegido = pedido if pedido is not None else propio
    if elegido is None:
        raise _invalido("Elegí el vendedor.")
    if not cliente_contacto.es_asignable(db, elegido):
        raise _invalido("Vendedor inexistente o deshabilitado")
    return elegido


# --- create ------------------------------------------------------------------------------------------------------


def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


def como_utc(valor: datetime) -> datetime:
    """A stored timestamp as aware UTC (SQLite, in unit tests, hands them back naive)."""
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def en_curso(reclamo: AltaClienteEnCurso) -> bool:
    """Its create is still running (a stale one died: its outcome is unknown)."""
    return reclamo.estado == ALTA_EN_CURSO and como_utc(reclamo.creado_el) > ahora_utc() - CLAIM_VENCIDO


def nombre_creador(db: Session, reclamo: AltaClienteEnCurso) -> Optional[str]:
    return db.scalar(select(Usuario.nombre).where(Usuario.id == reclamo.creado_por_usuario_id))


def _puede_saber(db: Session, chat_id: int, usuario_id: Optional[int]) -> bool:
    """Whether the user may link chats and read this one: only then a refusal says whose it is."""
    usuario = db.get(Usuario, usuario_id) if usuario_id is not None else None
    if usuario is None or not PermisosService(db).tiene_permiso(usuario, whatsapp_alta.PERMISO_VINCULAR):
        return False
    try:
        whatsapp_bandeja.chat(db, chat_id, whatsapp_accesos.lector_de(db, usuario))
    except cliente_contacto.ContactoError:
        return False
    return True


def _exigir_chat_libre(db: Session, chat_id: int, documento: str, usuario_id: Optional[int]) -> None:
    """409 when the chat has a customer, or its number a create of another document (the same document is `reclamar`'s
    own conflict). Whose they are is told only to who may link and read the chat. Holds the number until the claim is
    committed."""
    whatsapp_alta.bloquear_numero(db, chat_id)
    # The claim first: a create that ends between the two reads frees its claim in the commit that links the chat.
    reclamo = whatsapp_alta.reclamo_del_numero(db, chat_id, salvo_documento=documento)
    cust_id = whatsapp_alta.cliente_del_chat(db, chat_id)
    if cust_id is not None:
        detalle = MENSAJE_CHAT_VINCULADO
        if _puede_saber(db, chat_id, usuario_id):
            nombre = db.scalar(
                select(TBCustomer.cust_name).where(TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id == cust_id)
            )
            quien = f"N° {cust_id} · {nombre}" if nombre else f"N° {cust_id}"
            detalle = f"Este chat ya está vinculado al cliente {quien}. No se creó otro."
        raise AltaError(409, "chat_ya_vinculado", detalle)
    if reclamo is not None:
        detalle = MENSAJE_CHAT_CON_ALTA
        if _puede_saber(db, chat_id, usuario_id):
            quien = nombre_creador(db, reclamo) or "Otro usuario"
            estado = "está creando" if en_curso(reclamo) else "ya creó"
            falta = "" if en_curso(reclamo) else " y falta que GBP lo confirme"
            detalle = f"{quien} {estado} el cliente de este chat con otro documento{falta}. No se creó otro."
        raise AltaError(409, "chat_con_alta_pendiente", detalle)


def reclamar(db: Session, alta: AltaValida, usuario_id: Optional[int], chat_id: Optional[int] = None) -> datetime:
    """Claim the document for this create, committed at once (S12), with the WhatsApp chat it started from; returns the
    claim's time. Raises 409
    `alta_en_curso` while another create holds it, or `alta_por_confirmar` while an unknown GBP outcome of it is
    being confirmed (a stale `en_curso` claim is turned `incierto` here so the worker checks it), or what
    `_exigir_chat_libre` raises."""
    if chat_id is not None:
        try:
            _exigir_chat_libre(db, chat_id, alta.documento, usuario_id)
        except AltaError:
            db.rollback()  # frees the number
            raise
    momento = ahora_utc()
    db.add(
        AltaClienteEnCurso(
            documento=alta.documento,
            estado=ALTA_EN_CURSO,
            datos=asdict(alta) if chat_id is None else {**asdict(alta), CLAVE_CHAT: chat_id},
            creado_por_usuario_id=usuario_id,
            creado_el=momento,
            actualizado_el=momento,
        )
    )
    try:
        db.commit()
        return momento
    except IntegrityError:
        db.rollback()
    reclamo = db.get(AltaClienteEnCurso, alta.documento)
    if reclamo is None or en_curso(reclamo):
        db.rollback()
        # Gone meanwhile: the other create just ended; trying again finds its customer or a free document.
        raise AltaError(409, "alta_en_curso", MENSAJE_EN_CURSO)
    if reclamo.estado == ALTA_EN_CURSO:
        vencer_reclamos(db, momento, documento=alta.documento)
        partner.notificar(db)
    db.commit()
    raise AltaError(409, "alta_por_confirmar", MENSAJE_POR_CONFIRMAR)


def vencer_reclamos(db: Session, momento: datetime, documento: Optional[str] = None) -> int:
    """Turn the `en_curso` claims older than `CLAIM_VENCIDO` into `incierto`, due now. Does not commit."""
    query = db.query(AltaClienteEnCurso).filter(
        AltaClienteEnCurso.estado == ALTA_EN_CURSO, AltaClienteEnCurso.creado_el < momento - CLAIM_VENCIDO
    )
    if documento is not None:
        query = query.filter(AltaClienteEnCurso.documento == documento)
    return query.update(
        {
            AltaClienteEnCurso.estado: ALTA_INCIERTA,
            AltaClienteEnCurso.proximo_intento_el: momento,
            AltaClienteEnCurso.actualizado_el: momento,
        },
        synchronize_session=False,
    )


def _soltar(db: Session, documento: str) -> None:
    """Release the claim of a create that stopped before GBP made anything. If even that fails, the claim goes stale
    and the worker releases it once GBP shows nothing."""
    try:
        db.query(AltaClienteEnCurso).filter(AltaClienteEnCurso.documento == documento).delete(synchronize_session=False)
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        logger.error("clientes.alta: claim not released (%s)", type(error).__name__)


def numero_gbp(reclamo: AltaClienteEnCurso) -> Optional[int]:
    """The number GBP gave this create, when only saving it here failed; None while its GBP outcome is unknown."""
    return (reclamo.datos or {}).get(CLAVE_NUMERO_GBP)


def recordar_numero_gbp(reclamo: AltaClienteEnCurso, cust_id: int) -> None:
    reclamo.datos = {**(reclamo.datos or {}), CLAVE_NUMERO_GBP: cust_id}


def alta_del_reclamo(reclamo: AltaClienteEnCurso) -> AltaValida:
    """The validated create a claim keeps."""
    propios = {campo.name for campo in fields(AltaValida)}
    return AltaValida(**{campo: valor for campo, valor in reclamo.datos.items() if campo in propios})


def chat_del_reclamo(reclamo: AltaClienteEnCurso) -> Optional[int]:
    """The WhatsApp chat the create started from, if any."""
    return (reclamo.datos or {}).get(CLAVE_CHAT)


def solo_el_creado(reclamo: AltaClienteEnCurso, encontrados: dict[int, Any]) -> dict[int, Any]:
    """GBP's matches this claim may be settled with: only its own number once GBP gave it, else all of them."""
    propio = numero_gbp(reclamo)
    return encontrados if propio is None else {c: v for c, v in encontrados.items() if c == propio}


def _marcar_incierto(db: Session, documento: str, error: Exception, cust_id: Optional[int] = None) -> None:
    """Keep the claim as `incierto` for the worker (S11) and wake it, with the number GBP gave (`cust_id`) when it did:
    the customer exists, so a later GBP read without it never releases the document (review #2834 A1). If even that fails, the claim stays `en_curso`,
    goes stale, and is confirmed by the worker anyway."""
    try:
        momento = ahora_utc()
        reclamo = db.get(AltaClienteEnCurso, documento, populate_existing=True, with_for_update=True)
        if reclamo is not None:
            reclamo.estado = ALTA_INCIERTA
            reclamo.proximo_intento_el = momento + backoff(0)
            reclamo.ultimo_error = _descripcion_error(error)
            reclamo.actualizado_el = momento
            if cust_id is not None:
                recordar_numero_gbp(reclamo, cust_id)
        partner.notificar(db)
        db.commit()
    except SQLAlchemyError as fallo:
        db.rollback()
        logger.error("clientes.alta: unknown GBP outcome not recorded (%s)", type(fallo).__name__)


def _entero(valor: Any) -> Optional[int]:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


async def leer_gbp_por_documento(documento: str, reclamado_el: datetime) -> dict[int, dict[str, Any]]:
    """The GBP customers with this document changed since `VENTANA_RECONCILIACION` before the claim, as
    `{cust_id: GBP's row}`, read LIVE from GBP through the customer sync's `scriptCustomer` + `lastUpdate` read (never
    the local copy). Raises when the read fails or answers anything but GBP's customers (`filas_con_id`): an error row is
    never "GBP has no such customer", which would release the document for a duplicate."""
    # GBP's lastUpdate is in its local time, as the customer sync sends it.
    desde = (como_utc(reclamado_el) - VENTANA_RECONCILIACION).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    filas = await ERPWorkerClient()._fetch("scriptCustomer", {"lastUpdate": desde})
    encontrados: dict[int, dict[str, Any]] = {}
    for cust_id, fila in filas_con_id(filas, "cust_id"):
        try:
            if normalizar_documento(str(fila.get("cust_taxNumber") or "")) == documento:
                encontrados[cust_id] = fila
        except DocumentoInvalido:
            continue
    return encontrados


async def _reconciliar_gbp(documento: str, reclamado_el: datetime) -> dict[int, Optional[int]]:
    """`leer_gbp_por_documento` as `{cust_id: sm_id}`, for `confirmable`."""
    filas = await leer_gbp_por_documento(documento, reclamado_el)
    return {cust_id: _entero(fila.get("sm_id")) for cust_id, fila in filas.items()}


def confirmable(db: Session, encontrados: dict[int, Optional[int]]) -> Optional[int]:
    """The customer an unknown GBP outcome created, or None when the read cannot tell: exactly one match, whose number
    Pricing does not hold yet (a held number is another customer). GBP's seller tells nothing: every create gets the
    general WS user's "Pricing"."""
    if len(encontrados) != 1:
        return None
    (cust_id,) = encontrados
    if db.get(OdooCliente, cust_id) is not None:
        return None
    return cust_id


async def _crear_en_gbp(db: Session, alta: AltaValida, reclamado_el: datetime) -> int:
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
        _soltar(db, alta.documento)
        raise _deshabilitada() from error
    except GbpAltaRechazada as error:
        _soltar(db, alta.documento)
        logger.warning("clientes.alta: GBP refused (type %s, code %s)", alta.documento_tipo, error.codigo)
        raise AltaError(502, "gbp_rechazo", "GBP rechazó el alta del cliente. No se creó nada.") from error
    except GbpAltaIncierta as error:
        try:
            encontrados = await _reconciliar_gbp(alta.documento, reclamado_el)
        except Exception as lectura:  # noqa: BLE001 - any failure means "not confirmed"
            logger.warning("clientes.alta: GBP check after an unknown outcome failed (%s)", type(lectura).__name__)
            encontrados = None
        cust_id = confirmable(db, encontrados) if encontrados is not None else None
        if cust_id is None:
            logger.warning(
                "clientes.alta: unknown GBP outcome not confirmed (type %s, %s matches): left for the worker",
                alta.documento_tipo,
                "no read" if encontrados is None else len(encontrados),
            )
            _marcar_incierto(db, alta.documento, error)
            raise AltaError(503, "gbp_incierto", MENSAJE_INCIERTO) from error
        logger.info(
            "clientes.alta: unknown GBP outcome confirmed as cust_id %s (type %s)", cust_id, alta.documento_tipo
        )
        return cust_id


def _deshabilitada() -> AltaError:
    return AltaError(503, "alta_deshabilitada", "El alta de clientes en GBP está deshabilitada.")


def agregar_cliente(
    db: Session, alta: AltaValida, cust_id: int, usuario_id: Optional[int], odoo_proximo_intento_el: datetime
) -> OdooCliente:
    """Add the Pricing row, the customer's real seller (`cliente_vendedor`, when the claim has one), the `tb_customer`
    mirror (unless the sync already brought it) and the claim's deletion to the session, to be committed together.
    Shared by the create, the `odoo.clientes` worker and the screen's resolution. Text longer than its column is cut:
    only a claim taken before `validar` limited it has any, and GBP keeps it whole. Does not commit."""
    alta = replace(alta, **{campo: (getattr(alta, campo) or "")[:largo] or None for campo, largo in LARGOS.items()})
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
        odoo_proximo_intento_el=odoo_proximo_intento_el,
    )
    db.add(fila)
    if alta.sm_id is not None and db.get(ClienteVendedor, cust_id) is None:
        db.add(ClienteVendedor(cust_id=cust_id, sm_id=alta.sm_id, asignado_por=usuario_id))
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
                # GBP's seller ("Pricing") comes with the sync; the real one is `cliente_vendedor`.
                sm_id=None,
                cust_email=alta.email,
                cust_cellphone=alta.telefono,
                cust_inactive=False,
                cust_cd=datetime.now(),
            )
        )
    db.query(AltaClienteEnCurso).filter(AltaClienteEnCurso.documento == alta.documento).delete(
        synchronize_session=False
    )
    return fila


def _guardar(
    db: Session, alta: AltaValida, cust_id: int, usuario_id: int, chat_id: Optional[int]
) -> tuple[OdooCliente, Optional[int]]:
    """The Pricing row, the `tb_customer` mirror and the link of the WhatsApp chat, committed together with the claim's
    deletion; the row and the chat linked. On failure the
    claim stays (as `incierto` when that can still be saved), so the worker finds the customer in GBP and saves it."""
    try:
        # Not due for the worker while this request is still making the Odoo partner.
        fila = agregar_cliente(db, alta, cust_id, usuario_id, ahora_utc() + backoff(1))
        chat_vinculado = whatsapp_alta.vincular_chat(db, chat_id, cust_id, usuario_id)
        # Keeps the loaded values usable without a reload, so no transaction is open during the Odoo call.
        release_connection(db)
    except Exception as error:  # noqa: BLE001 - GBP already has the customer: whatever failed, it must be recovered
        db.rollback()
        logger.error(
            "clientes.alta: cust_id %s created in GBP but not saved in Pricing (%s)", cust_id, type(error).__name__
        )
        _marcar_incierto(db, alta.documento, error, cust_id)
        raise AltaError(
            500,
            "registro_local_fallido",
            f"El cliente se creó en GBP con el número {cust_id}, pero no se pudo guardar en Pricing. "
            "No lo vuelvas a crear: va a aparecer al buscar el documento en unos minutos.",
        ) from error
    return fila, chat_vinculado


async def _crear_en_odoo(db: Session, fila: OdooCliente) -> str:
    """The Odoo partner with the same number; on any failure the row stays pending for the worker."""
    cust_id = fila.pricing_cust_id
    try:
        usuario_id, valores = partner.person_for(fila), partner.valores_partner(fila)
        release_connection(db)
        partner_id = await run_in_threadpool(partner.pasar, valores, usuario_id)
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
    partner.registrar_fallo(db, fila, error)
    partner.notificar(db)
    try:
        db.commit()
    except SQLAlchemyError as fallo:
        db.rollback()
        logger.error("clientes.alta: Odoo failure of a new customer not recorded (%s)", type(fallo).__name__)
    return ODOO_PENDIENTE


async def crear(db: Session, datos: AltaClienteIn, usuario: Usuario) -> dict[str, Any]:
    """The whole create (module docstring). Raises `AltaError` for every answer but 201."""
    usuario_id = usuario.id
    require_odoo_key(db, usuario)
    alta = validar(db, datos)
    alta = replace(alta, sm_id=elegir_vendedor(db, usuario, datos.sm_id))
    reclamado_el = reclamar(db, alta, usuario_id, datos.whatsapp_chat_id)
    try:
        existentes = buscar(db, alta.documento)
        if existentes:
            raise AltaError(409, "documento_existente", "Ya existe un cliente con ese documento", existentes=existentes)
        if not settings.GBP_ALTA_CLIENTES_HABILITADA:
            raise _deshabilitada()
        # S12: nothing of this session stays open while GBP is awaited (up to its timeout).
        release_connection(db)
    except Exception:
        db.rollback()
        _soltar(db, alta.documento)
        raise

    cust_id = await _crear_en_gbp(db, alta, reclamado_el)
    fila, chat_vinculado = _guardar(db, alta, cust_id, usuario_id, datos.whatsapp_chat_id)
    await run_in_threadpool(whatsapp_alta.avisar_vinculo, db, chat_vinculado)
    odoo_estado = await _crear_en_odoo(db, fila)
    logger.info("clientes.alta: created cust_id %s (type %s), Odoo %s", cust_id, alta.documento_tipo, odoo_estado)
    return {
        "cust_id": cust_id,
        "nombre": alta.nombre,
        "documento": alta.documento,
        "odoo_estado": odoo_estado,
        "chat_vinculado": chat_vinculado,
    }


# Public steps of the create, for another channel's create of a customer (tn-pedidos-gbp: the Tienda Nube buyer).
# They are the same steps the alta endpoint runs, in the same order: validar -> buscar -> reclamar -> (buscar again)
# -> crear_en_gbp -> agregar_cliente; soltar_reclamo when it stops before GBP is called, marcar_incierto when the save after GBP fails.


def soltar_reclamo(db: Session, documento: str) -> None:
    """Release the claim of a create that stopped before GBP was called."""
    _soltar(db, documento)


def marcar_incierto(db: Session, documento: str, error: Exception, cust_id: int) -> None:
    """Leave the claim of the customer GBP created with `cust_id`, but Pricing could not save, to the `odoo.clientes`
    worker."""
    _marcar_incierto(db, documento, error, cust_id)


async def crear_en_gbp(db: Session, alta: AltaValida, reclamado_el: datetime) -> int:
    """Create the customer in GBP under the claim; raises `AltaError` (the claim is then released or left uncertain)."""
    return await _crear_en_gbp(db, alta, reclamado_el)
