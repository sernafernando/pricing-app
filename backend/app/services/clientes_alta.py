"""Creating a customer from Pricing (cargador-clientes PR3: S2, S3, S7, S10).

Always by document (S3, owner: "No, siempre con documento"): the document is searched first, and a document that
already exists in `odoo_clientes` or in GBP's `tb_customer` is never created again (409 with the existing customers).

The create (S7, owner: "el creador de clientes va a crear en gbp y en odoo, tendrían que tener el mismo número
igual"):
1. Validation (S2: name and document required; address only for shipping; phone and email optional), then the
   seller (gbp-ws-vendedores S1, S7). GBP has no seller parameter: the new customer takes the seller of the cliente
   base of the web-service user that creates it, so the create logs in as the chosen seller's own WS user. A creator
   with a seller of their own (`usuarios.sm_id`) and without `clientes.asignar_vendedor` always gets theirs; anyone
   else picks one, by default their own. A seller with no active WS user answers 409 `vendedor_sin_credencial` before
   anything is claimed: never another seller's user, never the general one.
2. The document is claimed: a `clientes_altas_en_curso` row, inserted and committed in a short transaction (S12: no
   lock, transaction or connection is held through the GBP call). A fresh claim of the same document answers 409
   `alta_en_curso`; an `incierto` one, or an `en_curso` one older than `CLAIM_VENCIDO` (a request that died, which
   may have created the customer), answers 409 `alta_por_confirmar`. The claim comes BEFORE the duplicate search, so
   no request can pass the search between another one's GBP success and its local commit.
3. The duplicate search and the GBP write flag; either stop releases the claim. The connection is then released.
4. GBP first: it gives the number. Refused -> 502, the claim released, nothing written. Unknown outcome
   (`GbpAltaIncierta`) -> one LIVE check of GBP's recently changed customers by document (`_reconciliar_gbp`, the
   same `scriptCustomer` + `lastUpdate` read the customer sync uses, never the local copy): exactly one match that
   Pricing does not hold yet, with the claimed seller (`confirmable`), is taken as the new customer; otherwise the claim stays `incierto` and the answer is 503
   `gbp_incierto` (S11). New creates of that document are then refused until the `odoo.clientes` worker confirms it
   by the same live read: it saves the customer, or releases the document once GBP shows nothing for
   `PLAZO_AUSENCIA`. Never a blind retry, which could create the customer twice in GBP.
5. The `odoo_clientes` row (origin `alta`) and a minimal `tb_customer` mirror, committed together with the claim's
   deletion (`agregar_cliente`, shared with the worker), so the card, the WhatsApp link and the search see the
   customer at once; the customer sync later overwrites the mirror with GBP's own data.
6. The Odoo partner with the same number, as the system operator. If that fails, the row stays `pendiente` and the
   `odoo.clientes` worker retries it; GBP is never called again for it.

Logs carry the cust_id and the document type only, never the document, name, phone or email.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import release_connection
from app.core.secretos import SecretoIlegible, SecretosNoConfigurados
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
from app.services.gbp import ws_vendedores
from app.services.gbp.credencial import CredencialGbp
from app.services.odoo import clientes as partner
from app.services.permisos_service import PermisosService
from app.workers.handlers.odoo_sync import _descripcion_error, backoff

logger = logging.getLogger(__name__)

COMP_ID = 1
# tb_fiscal_class.fc_id of Consumidor Final: the default for a DNI (S9a).
CONSUMIDOR_FINAL = 2
MAX_EXISTENTES = 20
NOMBRE_MAX = 100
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

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

MENSAJE_ENVIO = "Para envío, calle, localidad, CP y provincia son obligatorios"
MENSAJE_INCIERTO = (
    "No se pudo confirmar el alta en GBP. Se va a verificar automáticamente: no la repitas. "
    "Buscá el documento en unos minutos."
)
MENSAJE_EN_CURSO = "Otro usuario está dando de alta este documento"
MENSAJE_POR_CONFIRMAR = "Se está confirmando en GBP un alta anterior de este documento. Probá de nuevo en unos minutos."
PERMISO_ASIGNAR_VENDEDOR = "clientes.asignar_vendedor"
MENSAJE_SIN_CREDENCIAL = (
    "El vendedor elegido no tiene usuario de GBP cargado: un administrador lo tiene que cargar en "
    "Admin → Usuarios GBP. No se creó nada."
)
MENSAJE_CREDENCIAL_ILEGIBLE = (
    "La contraseña de GBP del vendedor no se puede leer: un administrador la tiene que volver a cargar en "
    "Admin → Usuarios GBP. No se creó nada."
)
MENSAJE_SIN_CLAVES = "Falta configurar GBP_WS_CREDENTIALS_KEYS en el servidor: no se puede crear el cliente."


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
    # The seller whose GBP WS user makes the create. Defaulted: a claim saved before sellers has none.
    sm_id: Optional[int] = None


# --- read side ---------------------------------------------------------------------------------------------------


def _puede_asignar(db: Session, usuario: Usuario) -> bool:
    return PermisosService(db).tiene_permiso(usuario, PERMISO_ASIGNAR_VENDEDOR)


def _vendedores(db: Session, usuario: Usuario) -> dict[str, Any]:
    """The seller part of the form (gbp-ws-vendedores S1): the sellers with an active WS user by name, the creator's
    default, and whether they may change it. A forced own seller is shown even without a WS user: the create then
    answers 409."""
    configurados = ws_vendedores.vendedores_configurados(db)
    propio = usuario.sm_id
    editable = propio is None or _puede_asignar(db, usuario)
    nombres = ws_vendedores.nombres_vendedores(db, sorted(configurados | ({propio} if propio is not None else set())))
    vendedores = sorted(
        ({"sm_id": sm_id, "nombre": nombres.get(sm_id)} for sm_id in configurados),
        key=lambda v: ((v["nombre"] or "").casefold(), v["sm_id"]),
    )
    vendedor = None
    if propio is not None and (not editable or propio in configurados):
        vendedor = {"sm_id": propio, "nombre": nombres.get(propio)}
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
        **_vendedores(db, usuario),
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


def elegir_vendedor(db: Session, usuario: Usuario, pedido: Optional[int]) -> int:
    """The seller of this create (gbp-ws-vendedores S1). A creator with a seller of their own and without
    `clientes.asignar_vendedor` always gets theirs (403 for another); anyone else picks one, by default their own
    (400 without one)."""
    propio = usuario.sm_id
    if propio is not None and not _puede_asignar(db, usuario):
        if pedido is not None and pedido != propio:
            raise AltaError(403, "vendedor_no_permitido", "Solo podés crear clientes con tu propio vendedor.")
        return propio
    elegido = pedido if pedido is not None else propio
    if elegido is None:
        raise _invalido("Elegí el vendedor.")
    return elegido


def credencial_del_vendedor(db: Session, sm_id: int) -> CredencialGbp:
    """The seller's active GBP WS user (gbp-ws-vendedores S7): 409 `vendedor_sin_credencial` without one or when its
    password cannot be read, 503 without the encryption keys. Never another seller's user, never the general one."""
    try:
        return ws_vendedores.credencial_de_vendedor(db, sm_id)
    except ws_vendedores.VendedorSinCredencial as error:
        raise AltaError(409, "vendedor_sin_credencial", MENSAJE_SIN_CREDENCIAL) from error
    except SecretoIlegible as error:
        logger.error("clientes.alta: the GBP WS password of sm_id %s cannot be read", sm_id)
        raise AltaError(409, "vendedor_sin_credencial", MENSAJE_CREDENCIAL_ILEGIBLE) from error
    except SecretosNoConfigurados as error:
        raise AltaError(503, "credenciales_sin_configurar", MENSAJE_SIN_CLAVES) from error


# --- create ------------------------------------------------------------------------------------------------------


def ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


def como_utc(valor: datetime) -> datetime:
    """A stored timestamp as aware UTC (SQLite, in unit tests, hands them back naive)."""
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def reclamar(db: Session, alta: AltaValida, usuario_id: Optional[int]) -> datetime:
    """Claim the document for this create, committed at once (S12); returns the claim's time. Raises 409
    `alta_en_curso` while another create holds it, or `alta_por_confirmar` while an unknown GBP outcome of it is
    being confirmed (a stale `en_curso` claim is turned `incierto` here so the worker checks it)."""
    momento = ahora_utc()
    db.add(
        AltaClienteEnCurso(
            documento=alta.documento,
            estado=ALTA_EN_CURSO,
            datos=asdict(alta),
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
    if reclamo is None or (reclamo.estado == ALTA_EN_CURSO and como_utc(reclamo.creado_el) > momento - CLAIM_VENCIDO):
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


def _marcar_incierto(db: Session, documento: str, error: Exception) -> None:
    """Keep the claim as `incierto` for the worker (S11) and wake it. If even that fails, the claim stays `en_curso`,
    goes stale, and is confirmed by the worker anyway."""
    try:
        momento = ahora_utc()
        db.query(AltaClienteEnCurso).filter(AltaClienteEnCurso.documento == documento).update(
            {
                AltaClienteEnCurso.estado: ALTA_INCIERTA,
                AltaClienteEnCurso.proximo_intento_el: momento + backoff(0),
                AltaClienteEnCurso.ultimo_error: _descripcion_error(error),
                AltaClienteEnCurso.actualizado_el: momento,
            },
            synchronize_session=False,
        )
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


async def _reconciliar_gbp(documento: str, reclamado_el: datetime) -> dict[int, Optional[int]]:
    """The GBP customers with this document changed since `VENTANA_RECONCILIACION` before the claim, as
    `{cust_id: sm_id}`, read LIVE from GBP through the customer sync's `scriptCustomer` + `lastUpdate` read (never the
    local copy). Raises when the read fails."""
    # GBP's lastUpdate is in its local time, as the customer sync sends it.
    desde = (como_utc(reclamado_el) - VENTANA_RECONCILIACION).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    filas = await ERPWorkerClient()._fetch("scriptCustomer", {"lastUpdate": desde})
    encontrados: dict[int, Optional[int]] = {}
    for fila in filas if isinstance(filas, list) else []:
        if not isinstance(fila, dict) or fila.get("cust_id") in (None, ""):
            continue
        try:
            if normalizar_documento(str(fila.get("cust_taxNumber") or "")) == documento:
                encontrados[int(fila["cust_id"])] = _entero(fila.get("sm_id"))
        except (DocumentoInvalido, TypeError, ValueError):
            continue
    return encontrados


def confirmable(db: Session, encontrados: dict[int, Optional[int]], sm_id: Optional[int]) -> Optional[int]:
    """The customer an unknown GBP outcome created, or None when the read cannot tell: exactly one match, whose number
    Pricing does not hold yet (a held number is another customer), and with the seller whose WS user made the create
    (gbp-ws-vendedores S8; a claim saved before sellers has none and is matched by document alone)."""
    if len(encontrados) != 1:
        return None
    ((cust_id, vendedor),) = encontrados.items()
    if db.get(OdooCliente, cust_id) is not None:
        return None
    if sm_id is not None and vendedor != sm_id:
        return None
    return cust_id


async def _crear_en_gbp(db: Session, alta: AltaValida, reclamado_el: datetime, credencial: CredencialGbp) -> int:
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
            ),
            credencial,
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
        cust_id = confirmable(db, encontrados, alta.sm_id) if encontrados is not None else None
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
    """Add the Pricing row, the `tb_customer` mirror (unless the sync already brought it) and the claim's deletion to
    the session, to be committed together. Shared by the create and the `odoo.clientes` worker. Does not commit."""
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
                sm_id=alta.sm_id,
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


def _guardar(db: Session, alta: AltaValida, cust_id: int, usuario_id: int) -> OdooCliente:
    """The Pricing row and the `tb_customer` mirror, committed together with the claim's deletion. On failure the
    claim stays (as `incierto` when that can still be saved), so the worker finds the customer in GBP and saves it."""
    try:
        # Not due for the worker while this request is still making the Odoo partner.
        fila = agregar_cliente(db, alta, cust_id, usuario_id, ahora_utc() + backoff(1))
        # Keeps the loaded values usable without a reload, so no transaction is open during the Odoo call.
        release_connection(db)
    except SQLAlchemyError as error:
        db.rollback()
        logger.error(
            "clientes.alta: cust_id %s created in GBP but not saved in Pricing (%s)", cust_id, type(error).__name__
        )
        _marcar_incierto(db, alta.documento, error)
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


async def crear(db: Session, datos: AltaClienteIn, usuario: Usuario) -> dict[str, Any]:
    """The whole create (module docstring). Raises `AltaError` for every answer but 201."""
    usuario_id = usuario.id
    alta = validar(db, datos)
    sm_id = elegir_vendedor(db, usuario, datos.sm_id)
    credencial = credencial_del_vendedor(db, sm_id)
    alta = replace(alta, sm_id=sm_id)
    reclamado_el = reclamar(db, alta, usuario_id)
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

    cust_id = await _crear_en_gbp(db, alta, reclamado_el, credencial)
    fila = _guardar(db, alta, cust_id, usuario_id)
    odoo_estado = await _crear_en_odoo(db, fila)
    logger.info("clientes.alta: created cust_id %s (type %s), Odoo %s", cust_id, alta.documento_tipo, odoo_estado)
    return {"cust_id": cust_id, "nombre": alta.nombre, "documento": alta.documento, "odoo_estado": odoo_estado}
