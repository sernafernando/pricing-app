"""CRM D4b pipeline (handoffs/crm-d4-plan.md §8): the admin's stages and each seller's opportunities with their history.

The owner's open answers are configuration here, not code: which stages exist and their default probability are rows
of `crm_etapas`, and who sees the whole team is the `crm.ver_equipo` permission (the router passes `equipo`)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.crm_oportunidades import CrmEtapa, CrmOportunidad, CrmOportunidadHistorial
from app.models.tb_customer import TBCustomer
from app.models.usuario import Usuario
from app.models.venta_fuera_pdf import VentaFueraOperacion
from app.services import cliente_contacto
from app.services.anura import contacto_cliente
from app.services.cliente_contacto import COMP_ID
from app.services.clientes_busqueda import condicion_busqueda
from app.services.permisos_service import PermisosService

E = CrmEtapa
O = CrmOportunidad  # noqa: E741 -- the module's one table alias, like C/M/P elsewhere
H = CrmOportunidadHistorial
Cu = TBCustomer
PERMISO = "crm.oportunidades"  # who has opportunities (the router's gate too)
# A change of any of these writes a history row: every field the seller edits (owner: all changes are history).
SEGUIDOS = (
    "etapa_id",
    "probabilidad",
    "monto_estimado",
    "proxima_accion",
    "fecha_proxima_accion",
    "usuario_id",
    "cust_id",
    "empresa",
    "segmento",
    "categoria",
    "observaciones",
)
# The opportunity's columns as the history stores them: its seller is `vendedor_id` there (`usuario_id` is who changed).
EN_HISTORIAL = {"usuario_id": "vendedor_id"}


class OportunidadError(Exception):
    """A request the rules refuse, with the HTTP status to answer."""

    def __init__(self, status: int, mensaje: str) -> None:
        super().__init__(mensaje)
        self.status = status


@dataclass
class Fila:
    """An opportunity with what its row shows next to it: the stage, the customer's name and the seller's."""

    oportunidad: CrmOportunidad
    etapa: str
    resultado: str
    cliente: Optional[str]
    vendedor: Optional[str]


@dataclass
class Cambio:
    etapa: str
    probabilidad: int
    monto_estimado: Decimal
    proxima_accion: Optional[str]
    fecha_proxima_accion: Optional[date]
    vendedor_id: Optional[int]
    cust_id: Optional[int]
    empresa: Optional[str]
    segmento: Optional[str]
    categoria: Optional[str]
    observaciones: Optional[str]
    usuario_id: Optional[int]  # who made the change
    creado_at: datetime


def hoy() -> date:
    """Today in the business timezone (Buenos Aires)."""
    return datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).date()


# --- stages -----------------------------------------------------------------------------------------------------


def etapas(db: Session) -> List[CrmEtapa]:
    return list(db.scalars(select(E).order_by(E.orden, E.id)))


def _nombre_libre(db: Session, nombre: str, propia: Optional[int] = None) -> None:
    otra = db.scalar(select(E.id).where(func.lower(E.nombre) == nombre.strip().lower(), E.id != (propia or 0)))
    if otra is not None:
        raise OportunidadError(409, f"Ya existe la etapa «{nombre.strip()}»")


def _guardar_etapa(db: Session, etapa: CrmEtapa) -> CrmEtapa:
    try:
        with db.begin_nested():
            db.add(etapa)
            db.flush()
    except IntegrityError as error:  # another admin saved the same name at the same time
        raise OportunidadError(409, "Ya existe una etapa con ese nombre") from error
    return etapa


def crear_etapa(db: Session, datos: Dict) -> CrmEtapa:
    _nombre_libre(db, datos["nombre"])
    return _guardar_etapa(db, E(**{**datos, "nombre": datos["nombre"].strip()}))


def editar_etapa(db: Session, etapa_id: int, cambios: Dict) -> CrmEtapa:
    """Edit a stage. A new default probability applies to the opportunities that enter it from now on; the ones
    already in it keep theirs."""
    etapa = db.get(E, etapa_id)
    if etapa is None:
        raise OportunidadError(404, "Etapa no encontrada")
    if "nombre" in cambios:
        _nombre_libre(db, cambios["nombre"], propia=etapa_id)
        cambios = {**cambios, "nombre": cambios["nombre"].strip()}
    for campo, valor in cambios.items():
        setattr(etapa, campo, valor)
    return _guardar_etapa(db, etapa)


# --- opportunities ----------------------------------------------------------------------------------------------


def _consulta():
    return (
        select(O, E.nombre, E.resultado, Cu.cust_name, Usuario.nombre)
        .join(E, E.id == O.etapa_id)
        .outerjoin(Cu, (Cu.comp_id == COMP_ID) & (Cu.cust_id == O.cust_id))
        .outerjoin(Usuario, Usuario.id == O.usuario_id)
    )


def _fila(r) -> Fila:
    o, etapa, resultado, cust_name, vendedor = r
    return Fila(o, etapa, resultado, cliente_contacto.texto(cust_name) if o.cust_id else None, vendedor)


def mes_en_utc(mes: str):
    """`YYYY-MM` as the [start, end) of that Buenos Aires month, in UTC."""
    anio, numero = (int(x) for x in mes.split("-"))
    zona = ZoneInfo(BUSINESS_TIMEZONE)
    desde = datetime(anio, numero, 1, tzinfo=zona)
    hasta = datetime(anio + numero // 12, numero % 12 + 1, 1, tzinfo=zona)
    return desde.astimezone(timezone.utc), hasta.astimezone(timezone.utc)


def listar(
    db: Session,
    *,
    usuario_id: Optional[int],
    etapa_id: Optional[int] = None,
    resultado: Optional[str] = None,
    mes: Optional[str] = None,
    cust_id: Optional[int] = None,
) -> List[Fila]:
    """The opportunities matching the filters (`usuario_id` None = every seller), next action first (overdue on
    top), then the ones without one, newest first."""
    consulta = _consulta()
    for columna, valor in (
        (O.usuario_id, usuario_id),
        (O.etapa_id, etapa_id),
        (E.resultado, resultado),
        (O.cust_id, cust_id),
    ):
        if valor is not None:
            consulta = consulta.where(columna == valor)
    if mes:
        desde, hasta = mes_en_utc(mes)
        consulta = consulta.where(O.creado_at >= desde, O.creado_at < hasta)
    orden = (O.fecha_proxima_accion.asc().nulls_last(), O.creado_at.desc(), O.id.desc())
    return [_fila(r) for r in db.execute(consulta.order_by(*orden))]


def fila(db: Session, oportunidad_id: int, *, lector: int, equipo: bool) -> Fila:
    """One opportunity; someone else's without the team permission does not exist for this user (404)."""
    r = db.execute(_consulta().where(O.id == oportunidad_id)).first()
    if r is None or (not equipo and r[0].usuario_id != lector):
        raise OportunidadError(404, "Oportunidad no encontrada")
    return _fila(r)


def _etapa_activa(db: Session, etapa_id: int) -> CrmEtapa:
    etapa = db.get(E, etapa_id)
    if etapa is None or not etapa.activa:
        raise OportunidadError(422, "La etapa no existe o está inactiva")
    return etapa


def _validar(db: Session, o: CrmOportunidad) -> None:
    if o.cust_id is None and not (o.empresa or "").strip():
        raise OportunidadError(422, "Indicá el cliente o la empresa")
    if o.cust_id is not None and db.get(Cu, (COMP_ID, o.cust_id)) is None:
        raise OportunidadError(422, "Cliente no encontrado")


def _historial(db: Session, o: CrmOportunidad, quien: int) -> None:
    db.add(H(oportunidad_id=o.id, usuario_id=quien, **{EN_HISTORIAL.get(c, c): getattr(o, c) for c in SEGUIDOS}))


def _vendedor_activo(db: Session, usuario_id: int) -> None:
    """Another seller must be a real, active user who may open opportunities: a 422, never the foreign key's 500
    nor an opportunity its seller can never see (ecc2 and piconf pre-reviews)."""
    usuario = db.scalar(select(Usuario).where(Usuario.id == usuario_id, Usuario.activo.is_(True)))
    if usuario is None:
        raise OportunidadError(422, "El vendedor no existe o está inactivo")
    if not PermisosService(db).tiene_permiso(usuario, PERMISO):
        raise OportunidadError(422, f"El vendedor no tiene el permiso {PERMISO}")


def crear(db: Session, datos: Dict, *, lector: int, equipo: bool) -> CrmOportunidad:
    """A new opportunity for `datos["usuario_id"]` (default: the reader; another seller needs the team permission).
    A probability left out is the stage's default."""
    vendedor = datos.pop("usuario_id", None) or lector
    if vendedor != lector and not equipo:
        raise OportunidadError(403, "Permiso requerido: crm.ver_equipo")
    if vendedor != lector:
        _vendedor_activo(db, vendedor)
    etapa = _etapa_activa(db, datos["etapa_id"])
    if datos.get("probabilidad") is None:
        datos["probabilidad"] = etapa.probabilidad
    o = O(**datos, usuario_id=vendedor, actualizado_por=lector)
    _validar(db, o)
    db.add(o)
    db.flush()
    _historial(db, o, lector)
    db.flush()
    return o


def _comparable(campo: str, valor):
    return Decimal(str(valor)).quantize(Decimal("0.01")) if campo == "monto_estimado" and valor is not None else valor


def editar(db: Session, oportunidad_id: int, cambios: Dict, *, lector: int, equipo: bool) -> CrmOportunidad:
    """A partial edit. A new stage without a typed probability takes the stage's default. Any change of a followed
    field writes one history row."""
    # Two edits at once: the second waits, so the last history row is the row as it stays (piconf pre-review N4).
    db.execute(select(O.id).where(O.id == oportunidad_id).with_for_update())
    o = fila(db, oportunidad_id, lector=lector, equipo=equipo).oportunidad
    if cambios.get("usuario_id") not in (None, o.usuario_id) and not equipo:
        raise OportunidadError(403, "Permiso requerido: crm.ver_equipo")
    if "usuario_id" in cambios and cambios["usuario_id"] is None:
        del cambios["usuario_id"]
    if cambios.get("usuario_id") not in (None, o.usuario_id):
        _vendedor_activo(db, cambios["usuario_id"])
    if cambios.get("etapa_id") not in (None, o.etapa_id):
        etapa = _etapa_activa(db, cambios["etapa_id"])
        if cambios.get("probabilidad") is None:
            cambios["probabilidad"] = etapa.probabilidad
    antes = {c: _comparable(c, getattr(o, c)) for c in SEGUIDOS}
    for campo, valor in cambios.items():
        if campo in ("etapa_id", "probabilidad", "monto_estimado", "segmento") and valor is None:
            raise OportunidadError(422, f"`{campo}` no puede quedar vacío")
        setattr(o, campo, _comparable(campo, valor))
    _validar(db, o)
    o.actualizado_por = lector
    if any(_comparable(c, getattr(o, c)) != antes[c] for c in SEGUIDOS):
        db.flush()
        _historial(db, o, lector)
    db.flush()
    return o


def historial(db: Session, oportunidad_id: int) -> List[Cambio]:
    """The opportunity's changes, newest first."""
    filas = db.execute(
        select(H, E.nombre).join(E, E.id == H.etapa_id).where(H.oportunidad_id == oportunidad_id).order_by(H.id.desc())
    )
    return [
        Cambio(
            etapa=nombre,
            probabilidad=h.probabilidad,
            monto_estimado=h.monto_estimado,
            proxima_accion=h.proxima_accion,
            fecha_proxima_accion=h.fecha_proxima_accion,
            vendedor_id=h.vendedor_id,
            cust_id=h.cust_id,
            empresa=h.empresa,
            segmento=h.segmento,
            categoria=h.categoria,
            observaciones=h.observaciones,
            usuario_id=h.usuario_id,
            creado_at=h.creado_at,
        )
        for h, nombre in filas
    ]


def buscar_clientes(db: Session, q: str, limit: int) -> List[TBCustomer]:
    """The form's customer picker: the company's customers matching `q` with the Clientes list search, by name."""
    return list(
        db.scalars(
            select(Cu)
            .where(Cu.comp_id == COMP_ID, condicion_busqueda(q))
            .order_by(Cu.cust_name, Cu.cust_id)
            .limit(limit)
        )
    )


def vendedores(db: Session) -> List[Usuario]:
    """The sellers to pick or filter by: the active users with a GBP seller, plus whoever has an opportunity (a
    seller without `sm_id`, or one deactivated since), by name."""
    con_oportunidad = select(O.usuario_id)
    return list(
        db.scalars(
            select(Usuario)
            .where(or_(and_(Usuario.activo.is_(True), Usuario.sm_id.isnot(None)), Usuario.id.in_(con_oportunidad)))
            .order_by(func.lower(Usuario.nombre), Usuario.id)
        )
    )


def cliente_en_alcance(db: Session, cust_id: int, alcance: Optional[Tuple[str, ...]]) -> bool:
    """Whether the viewer may see customer `cust_id`'s contact: Métricas > Clientes' rule (metricas-vendedor-scope
    S2). `alcance` is `visibilidad.alcance_vendedor`'s: None = every customer, else the seller names whose fuera
    documents count (empty: none)."""
    if alcance is None:
        return True
    if not alcance:
        return False
    propio = select(VentaFueraOperacion.id).where(
        VentaFueraOperacion.cliente_codigo == str(cust_id), VentaFueraOperacion.vendedor.in_(alcance)
    )
    return db.scalar(propio.limit(1)) is not None


def contacto(db: Session, o: CrmOportunidad, alcance: Optional[Tuple[str, ...]]) -> contacto_cliente.ContactoCliente:
    """The customer's last contact by call or WhatsApp (the customer panel's); none for a prospect, and none for a
    customer outside the viewer's scope: an opportunity on any customer never opens its calls (piconf pre-review S1)."""
    if o.cust_id is None or not cliente_en_alcance(db, o.cust_id, alcance):
        return contacto_cliente.ContactoCliente()
    return contacto_cliente.contacto(db, o.cust_id, hoy=hoy())
