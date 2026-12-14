"""The tasks proxy (study §8.4): Pricing's task screens read and write Odoo's `project.task` AS the logged-in person,
with his own key (`OdooCliente` from P1). Odoo's own rights and record rules decide what he sees and may do; nothing
here widens them.

- Assignees: `project.task.user_ids` are `res.users`, so Pricing usuario_ids map to twin uids (`uids_de`); users
  without a live twin are refused (`InvitadosSinCuenta`, as in the calendar). Rows show a twin as his usuario_id and
  anyone else by Odoo's name.
- Deadlines: Odoo 18's `date_deadline` is a datetime (naive UTC); the API speaks timezone-aware datetimes.
- Priority: Odoo's star is the string "0" / "1"; the API speaks 0 / 1. Descriptions: plain text in and out.
- `pricing_cust_id` / `pricing_ref` (module `pricing_bridge_links`, §8.2, may not be installed) are only named when
  the request itself uses `cust_id` / `ref`, as in the calendar.
- "mover": the card takes its neighbour's sequence + 1; the cards after the neighbour are shifted only when one of them
  would collide. Without a neighbour the card goes first: one below the column's smallest sequence (0 in an empty
  column), so no other card is written. The target column must belong to the task's project; the moved card is
  written before any shift, and the column read is capped at the board's 500 cards.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.equipo import Equipo, EquipoMiembro
from app.models.usuario import Usuario
from app.schemas.odoo_tareas import (
    TareaEtapaOut,
    PersonaTarea,
    ProyectoCrear,
    ProyectoDetalle,
    ProyectoEditar,
    ProyectoEquipo,
    ProyectoEtapas,
    ProyectoMiembro,
    ProyectoOut,
    ProyectoTarea,
    TableroOut,
    TareaCrear,
    TareaEditar,
    TareaOut,
)
from app.services.odoo.calendario import (
    InvitadosSinCuenta,
    _id_m2o,
    _nombre_m2o,
    a_odoo,
    desde_odoo,
    html_a_texto,
    texto_a_html,
)
from app.services.odoo.credenciales import (
    OdooCliente,
    partners_de,
    personas_invitables,
    uids_de,
    usuarios_de_partners,
    usuarios_de_uids,
)
from app.services.odoo.rpc import OdooError, OdooNoExiste, OdooValidacion

logger = logging.getLogger(__name__)

TAREA = "project.task"
ETAPA = "project.task.type"
PROYECTO = "project.project"
ETIQUETA = "project.tags"
USUARIO = "res.users"
PARTNER = "res.partner"
ETAPAS_INICIALES = ("Pendiente", "En curso", "Hecho")
LIMITE = 500
CERRADAS = ["1_done", "1_canceled"]
CAMPOS = [
    "name",
    "project_id",
    "stage_id",
    "user_ids",
    "date_deadline",
    "priority",
    "state",
    "tag_ids",
    "description",
    "sequence",
]
CAMPOS_VINCULO = ["pricing_cust_id", "pricing_ref"]


class VecinoAjeno(OdooValidacion):
    """`despues_de_id` is not a card of the target column (answers 422 like Odoo's own validation)."""

    def __init__(self) -> None:
        super().__init__(f"{TAREA}.mover", "La tarea de referencia no está en esa columna.")


class EtapaAjena(OdooValidacion):
    """`etapa_id` is not a column of the task's project (answers 422 like Odoo's own validation)."""

    def __init__(self) -> None:
        super().__init__(f"{TAREA}.mover", "La columna no es de este proyecto.")


class TareaSinProyecto(OdooValidacion):
    """A private task has no project, so it has no columns to move between (answers 422)."""

    def __init__(self) -> None:
        super().__init__(f"{TAREA}.mover", "La tarea no tiene proyecto: no se puede mover de columna.")


# --- pure mapping -----------------------------------------------------------------------------------------------


def calcular_orden(
    tarjetas: Sequence[tuple[int, int]], despues_de_id: Optional[int]
) -> tuple[int, list[tuple[list[int], int]]]:
    """The moved card's new sequence, and the shifts `[(ids, new sequence)]` the later cards need.

    `tarjetas` are the target column's OTHER cards as (id, sequence), in board order (sequence, id).
    """
    if despues_de_id is None:
        return (tarjetas[0][1] - 1 if tarjetas else 0), []
    posicion = next((i for i, (tarjeta_id, _) in enumerate(tarjetas) if tarjeta_id == despues_de_id), None)
    if posicion is None:
        raise VecinoAjeno()
    nueva = tarjetas[posicion][1] + 1
    despues = tarjetas[posicion + 1 :]
    if not despues or despues[0][1] > nueva:
        return nueva, []
    # every later card moves by the same amount so it lands after `nueva` and keeps its order
    salto = nueva + 1 - despues[0][1]
    grupos: dict[int, list[int]] = {}
    for tarjeta_id, secuencia in despues:
        grupos.setdefault(secuencia + salto, []).append(tarjeta_id)
    return nueva, [(ids, secuencia) for secuencia, ids in grupos.items()]


def dominio_mias(uid: int, cust_id: Optional[int]) -> list:
    """The person's open tasks across projects, optionally linked to one customer."""
    dominio: list = [("user_ids", "in", [uid]), ("state", "not in", list(CERRADAS))]
    if cust_id is not None:
        dominio.append(("pricing_cust_id", "=", cust_id))
    return dominio


def valores_tarea(cambios: dict[str, Any], uids: Optional[list[int]]) -> dict[str, Any]:
    """The API's fields that were sent -> Odoo `project.task` values. `uids` replaces the assignees."""
    valores: dict[str, Any] = {}
    if "proyecto_id" in cambios:
        valores["project_id"] = cambios["proyecto_id"]
    if "nombre" in cambios:
        valores["name"] = cambios["nombre"]
    if "etapa_id" in cambios:
        valores["stage_id"] = cambios["etapa_id"]
    if uids is not None:
        valores["user_ids"] = [(6, 0, uids)]
    if "vence" in cambios:
        valores["date_deadline"] = a_odoo(cambios["vence"]) if cambios["vence"] else False
    if cambios.get("prioridad") is not None:
        valores["priority"] = str(cambios["prioridad"])
    if "descripcion" in cambios:
        valores["description"] = texto_a_html(cambios["descripcion"]) if cambios["descripcion"] else False
    if "cust_id" in cambios:
        valores["pricing_cust_id"] = cambios["cust_id"] if cambios["cust_id"] is not None else False
    if "ref" in cambios:
        valores["pricing_ref"] = cambios["ref"] or False
    return valores


def esta_vencida(vence: Optional[datetime], estado: Optional[str], ahora: datetime) -> bool:
    """Past its deadline and still open."""
    return vence is not None and vence < ahora and estado not in CERRADAS


# --- Odoo calls -------------------------------------------------------------------------------------------------


def _campos(con_vinculo: bool) -> list[str]:
    return CAMPOS + CAMPOS_VINCULO if con_vinculo else list(CAMPOS)


def _nombres(cliente: OdooCliente, modelo: str, ids: set[int]) -> dict[int, str]:
    """id -> display name, in one `read` (none when there are no ids)."""
    if not ids:
        return {}
    filas = cliente.call(modelo, "read", sorted(ids), fields=["name"]) or []
    return {f["id"]: f.get("name") or "" for f in filas}


def filas_tarea(db: Session, cliente: OdooCliente, tareas: list[dict], con_vinculo: bool) -> list[TareaOut]:
    """Odoo task rows -> API rows: tag names and non-twin assignee names come in one extra read each."""
    etiquetas = _nombres(cliente, ETIQUETA, {e for t in tareas for e in (t.get("tag_ids") or [])})
    uids = {u for t in tareas for u in (t.get("user_ids") or [])}
    usuario_de_uid = usuarios_de_uids(db, sorted(uids))
    nombres = _nombres(cliente, USUARIO, uids - set(usuario_de_uid))
    ahora = datetime.now(timezone.utc)

    filas: list[TareaOut] = []
    for tarea in tareas:
        proyecto_id = _id_m2o(tarea.get("project_id"))
        vence = desde_odoo(tarea.get("date_deadline"))
        estado = tarea.get("state") or None
        filas.append(
            TareaOut(
                id=tarea["id"],
                nombre=tarea.get("name") or "",
                proyecto=(
                    ProyectoTarea(id=proyecto_id, nombre=_nombre_m2o(tarea.get("project_id")))
                    if proyecto_id is not None
                    else None
                ),
                etapa_id=_id_m2o(tarea.get("stage_id")),
                asignados=[
                    PersonaTarea(usuario_id=usuario_de_uid[u])
                    if u in usuario_de_uid
                    else PersonaTarea(nombre=nombres.get(u))
                    for u in tarea.get("user_ids") or []
                ],
                vence=vence,
                vencida=esta_vencida(vence, estado, ahora),
                prioridad=1 if str(tarea.get("priority") or "0") != "0" else 0,
                estado=estado,
                etiquetas=[etiquetas[e] for e in tarea.get("tag_ids") or [] if e in etiquetas],
                descripcion=html_a_texto(tarea.get("description")),
                cust_id=(tarea.get("pricing_cust_id") or None) if con_vinculo else None,
                ref=(tarea.get("pricing_ref") or None) if con_vinculo else None,
                orden=tarea.get("sequence") or 0,
            )
        )
    return filas


def _leer(db: Session, cliente: OdooCliente, tarea_id: int, con_vinculo: bool) -> TareaOut:
    tareas = cliente.call(TAREA, "read", [tarea_id], fields=_campos(con_vinculo))
    if not tareas:
        raise OdooNoExiste(f"{TAREA}.read", "missing")
    return filas_tarea(db, cliente, tareas, con_vinculo)[0]


def _uids_asignados(db: Session, asignados: Sequence[int]) -> list[int]:
    """Each assigned user's twin uid, in the order given; refuses users without a live twin."""
    pedidos = list(dict.fromkeys(asignados))
    mapa = uids_de(db, pedidos)
    faltan = [u for u in pedidos if u not in mapa]
    if faltan:
        raise InvitadosSinCuenta(faltan)
    return [mapa[u] for u in pedidos]


def listar_proyectos(cliente: OdooCliente) -> list[ProyectoOut]:
    """Active projects the person may see, each with the count of his open tasks in it."""
    proyectos = cliente.call(
        PROYECTO, "search_read", [("active", "=", True)], fields=["name"], order="sequence, name", limit=LIMITE
    )
    grupos = cliente.call(
        TAREA, "read_group", dominio_mias(cliente.uid, None), ["project_id"], ["project_id"], lazy=False
    )
    abiertas = {_id_m2o(g.get("project_id")): g.get("__count", 0) for g in grupos or []}
    return [
        ProyectoOut(id=p["id"], nombre=p.get("name") or "", mis_abiertas=abiertas.get(p["id"], 0))
        for p in proyectos or []
    ]


def tablero(db: Session, cliente: OdooCliente, proyecto_id: int, plegadas: bool) -> TableroOut:
    """The project's columns in order and its tasks; tasks in folded columns only when `plegadas`."""
    etapas = (
        cliente.call(
            ETAPA,
            "search_read",
            [("project_ids", "in", proyecto_id)],
            fields=["name", "fold", "sequence"],
            order="sequence, id",
        )
        or []
    )
    dominio: list = [("project_id", "=", proyecto_id)]
    plegadas_ids = [e["id"] for e in etapas if e.get("fold")]
    if not plegadas and plegadas_ids:
        dominio.append(("stage_id", "not in", plegadas_ids))
    tareas = cliente.call(TAREA, "search_read", dominio, fields=CAMPOS, order="sequence, id", limit=LIMITE)
    return TableroOut(
        etapas=[TareaEtapaOut(id=e["id"], nombre=e.get("name") or "", plegada=bool(e.get("fold"))) for e in etapas],
        tareas=filas_tarea(db, cliente, tareas or [], False),
    )


def mis_tareas(db: Session, cliente: OdooCliente, cust_id: Optional[int] = None) -> list[TareaOut]:
    """The person's open tasks across projects, by deadline (no deadline last)."""
    con_vinculo = cust_id is not None
    tareas = cliente.call(
        TAREA,
        "search_read",
        dominio_mias(cliente.uid, cust_id),
        fields=_campos(con_vinculo),
        order="date_deadline asc, id asc",
        limit=LIMITE,
    )
    return filas_tarea(db, cliente, tareas or [], con_vinculo)


def obtener_tarea(db: Session, cliente: OdooCliente, tarea_id: int) -> TareaOut:
    """One task's row (study §9.5). A search, not a `read`: a task the person may not see is simply not found, so
    gone and not visible are both `OdooNoExiste` (404)."""
    tareas = cliente.call(TAREA, "search_read", [("id", "=", tarea_id)], fields=CAMPOS, limit=1)
    if not tareas:
        raise OdooNoExiste(f"{TAREA}.search_read", "missing")
    return filas_tarea(db, cliente, tareas, False)[0]


def crear_tarea(db: Session, cliente: OdooCliente, datos: TareaCrear) -> TareaOut:
    """Creates the task with exactly the assignees sent; without `etapa_id` it goes to the project's first column."""
    cambios = datos.model_dump(exclude={"asignados"}, exclude_none=True)
    uids = _uids_asignados(db, datos.asignados)
    if "etapa_id" not in cambios:
        primera = cliente.call(
            ETAPA, "search", [("project_ids", "in", datos.proyecto_id)], limit=1, order="sequence, id"
        )
        if primera:
            cambios["etapa_id"] = primera[0]
    creado = cliente.call(TAREA, "create", valores_tarea(cambios, uids))
    tarea_id = creado[0] if isinstance(creado, list) else creado
    return _leer(db, cliente, int(tarea_id), "cust_id" in cambios or "ref" in cambios)


def editar_tarea(db: Session, cliente: OdooCliente, tarea_id: int, datos: TareaEditar) -> TareaOut:
    """Writes only the fields that were sent; a new `asignados` list replaces the assignees."""
    cambios = datos.model_dump(exclude_unset=True)
    asignados = cambios.pop("asignados", None)
    uids = _uids_asignados(db, asignados) if asignados is not None else None
    valores = valores_tarea(cambios, uids)
    if valores:
        cliente.call(TAREA, "write", [tarea_id], valores)
    return _leer(db, cliente, tarea_id, "cust_id" in cambios or "ref" in cambios)


def mover_tarea(
    db: Session, cliente: OdooCliente, tarea_id: int, etapa_id: int, despues_de_id: Optional[int]
) -> TareaOut:
    """Moves the card to `etapa_id` after `despues_de_id` (first when None), within the task's own project."""
    propia = cliente.call(TAREA, "read", [tarea_id], fields=["project_id"])
    if not propia:
        raise OdooNoExiste(f"{TAREA}.read", "missing")
    proyecto_id = _id_m2o(propia[0].get("project_id"))
    if proyecto_id is None:
        raise TareaSinProyecto()
    if not cliente.call(ETAPA, "search", [("id", "=", etapa_id), ("project_ids", "in", proyecto_id)], limit=1):
        raise EtapaAjena()
    otras = cliente.call(
        TAREA,
        "search_read",
        [("project_id", "=", proyecto_id), ("stage_id", "=", etapa_id), ("id", "!=", tarea_id)],
        fields=["sequence"],
        order="sequence, id",
        limit=LIMITE,
    )
    nueva, desplazar = calcular_orden([(t["id"], t.get("sequence") or 0) for t in otras or []], despues_de_id)
    # the card first: a refusal mid-way can only leave a stale neighbour order, never a half-moved card
    cliente.call(TAREA, "write", [tarea_id], {"stage_id": etapa_id, "sequence": nueva})
    for ids, secuencia in desplazar:
        cliente.call(TAREA, "write", ids, {"sequence": secuencia})
    return _leer(db, cliente, tarea_id, False)


# --- project administration (`odoo.proyectos`) ------------------------------------------------------------------
#
# A project is created only-for-its-followers (`privacy_visibility = followers`): its members are Odoo followers, and
# its tasks follow the project's visibility. Followers that are not Pricing users are shown by Odoo's name and never
# touched; the caller's own partner is never unsubscribed. Projects and stages are never deleted from here.


class MiembrosSinCuenta(OdooValidacion):
    """A chosen member has no live Odoo twin, so he cannot follow the project (answers 422)."""

    def __init__(self) -> None:
        super().__init__(f"{PROYECTO}.message_subscribe", "Alguno de los miembros no tiene usuario en Odoo.")


class EtapaOmitida(OdooValidacion):
    """A current stage of the project is missing from the new order: Pricing never deletes stages (answers 422)."""

    def __init__(self) -> None:
        super().__init__(f"{ETAPA}.write", "No se pueden borrar etapas desde Pricing.")


class EtapaDeOtroProyecto(OdooValidacion):
    """A stage id that is not one of the project's stages (answers 422)."""

    def __init__(self) -> None:
        super().__init__(f"{ETAPA}.write", "La etapa no es de este proyecto.")


class EtapaCompartida(OdooValidacion):
    """A stage to rename or reorder is also used by other projects: writing it would change their boards (422)."""

    def __init__(self) -> None:
        super().__init__(f"{ETAPA}.write", "Esta etapa la usan otros proyectos; no se puede cambiar desde acá.")


class ProyectoIncompleto(OdooValidacion):
    """The project was created but a later step (stages, followers) failed: the id lets the person finish it (422)."""

    def __init__(self, proyecto_id: int) -> None:
        super().__init__(
            f"{PROYECTO}.create",
            f"El proyecto se creó (n.º {proyecto_id}) pero no se terminó de configurar: "
            "abrilo con «Editar proyecto» y volvé a guardar.",
        )
        self.proyecto_id = proyecto_id


class EtapaRepetida(OdooValidacion):
    """The same stage id twice in the new order (answers 422)."""

    def __init__(self) -> None:
        super().__init__(f"{ETAPA}.write", "Una etapa aparece dos veces.")


def equipos(db: Session) -> list[ProyectoEquipo]:
    """Every Pricing team with its members that have a live Odoo twin (the people a project can show to). The global
    color layer (`es_global`) is a sentinel, not a group of people: it is left out."""
    invitables = {usuario_id for usuario_id, _ in personas_invitables(db, excluir_id=0)}
    miembros: dict[int, list[int]] = {}
    for equipo_id, usuario_id in db.query(EquipoMiembro.equipo_id, EquipoMiembro.usuario_id).all():
        if usuario_id in invitables:
            miembros.setdefault(equipo_id, []).append(usuario_id)
    return [
        ProyectoEquipo(id=equipo.id, nombre=equipo.nombre, usuario_ids=sorted(miembros.get(equipo.id, [])))
        for equipo in db.query(Equipo).filter(Equipo.es_global.is_(False)).order_by(Equipo.nombre, Equipo.id).all()
    ]


def _partners_miembros(db: Session, miembros: Sequence[int]) -> list[int]:
    """Each member's twin partner, in the order given; refuses members without a live twin."""
    pedidos = list(dict.fromkeys(miembros))
    mapa = partners_de(db, pedidos)
    if any(u not in mapa for u in pedidos):
        raise MiembrosSinCuenta()
    return [mapa[u] for u in pedidos]


def _etapas(cliente: OdooCliente, proyecto_id: int, campos: Sequence[str] = ("name", "fold")) -> list[dict]:
    return (
        cliente.call(
            ETAPA, "search_read", [("project_ids", "in", [proyecto_id])], fields=list(campos), order="sequence, id"
        )
        or []
    )


def _etapas_out(etapas: Sequence[dict]) -> list[TareaEtapaOut]:
    return [TareaEtapaOut(id=e["id"], nombre=e.get("name") or "", plegada=bool(e.get("fold"))) for e in etapas]


def _proyecto(cliente: OdooCliente, proyecto_id: int, campos: list[str]) -> dict:
    filas = cliente.call(PROYECTO, "read", [proyecto_id], fields=campos)
    if not filas:
        raise OdooNoExiste(f"{PROYECTO}.read", "missing")
    return filas[0]


def detalle_proyecto(db: Session, cliente: OdooCliente, proyecto_id: int) -> ProyectoDetalle:
    """The project's name, its followers (Pricing users or Odoo names) and its stages in order."""
    proyecto = _proyecto(cliente, proyecto_id, ["name", "message_partner_ids"])
    partner_ids = list(proyecto.get("message_partner_ids") or [])
    usuario_de = usuarios_de_partners(db, partner_ids)
    nombres_pricing = (
        dict(db.query(Usuario.id, Usuario.nombre).filter(Usuario.id.in_(list(usuario_de.values()))).all())
        if usuario_de
        else {}
    )
    ajenos = [p for p in partner_ids if p not in usuario_de]
    nombres_odoo = (
        {p["id"]: p.get("name") or "" for p in cliente.call(PARTNER, "read", ajenos, fields=["name"]) or []}
        if ajenos
        else {}
    )
    miembros = [
        ProyectoMiembro(usuario_id=usuario_de[p], nombre=nombres_pricing.get(usuario_de[p]) or "")
        if p in usuario_de
        else ProyectoMiembro(usuario_id=None, nombre=nombres_odoo.get(p, ""))
        for p in partner_ids
    ]
    return ProyectoDetalle(
        id=proyecto_id,
        nombre=proyecto.get("name") or "",
        miembros=miembros,
        etapas=_etapas_out(_etapas(cliente, proyecto_id)),
    )


def crear_proyecto(db: Session, cliente: OdooCliente, datos: ProyectoCrear) -> ProyectoDetalle:
    """Creates a followers-only project with the default stages; its members and the creator follow it."""
    partners = _partners_miembros(db, datos.miembros)
    if cliente.partner_id is not None and cliente.partner_id not in partners:
        partners.append(cliente.partner_id)
    creado = cliente.call(PROYECTO, "create", {"name": datos.nombre, "privacy_visibility": "followers"})
    proyecto_id = int(creado[0] if isinstance(creado, list) else creado)
    try:  # Odoo has no transaction across calls: a failure from here on leaves the project half set up
        for secuencia, nombre in enumerate(ETAPAS_INICIALES, start=1):
            cliente.call(ETAPA, "create", {"name": nombre, "sequence": secuencia, "project_ids": [(4, proyecto_id)]})
        if partners:
            cliente.call(PROYECTO, "message_subscribe", [proyecto_id], partner_ids=partners)
    except OdooError as error:
        logger.warning("Odoo project %s created but its setup failed (%s)", proyecto_id, type(error).__name__)
        raise ProyectoIncompleto(proyecto_id) from error
    return detalle_proyecto(db, cliente, proyecto_id)


def editar_proyecto(db: Session, cliente: OdooCliente, proyecto_id: int, datos: ProyectoEditar) -> ProyectoDetalle:
    """Renames the project and/or replaces its Pricing-user followers with `miembros`."""
    cambios = datos.model_dump(exclude_unset=True)
    deseados = _partners_miembros(db, cambios["miembros"]) if "miembros" in cambios else None
    if "nombre" in cambios:
        cliente.call(PROYECTO, "write", [proyecto_id], {"name": cambios["nombre"]})
    if deseados is not None:
        actuales = list(_proyecto(cliente, proyecto_id, ["message_partner_ids"]).get("message_partner_ids") or [])
        de_pricing = set(usuarios_de_partners(db, actuales))
        sumar = [p for p in deseados if p not in actuales]
        quitar = [p for p in actuales if p in de_pricing and p not in deseados and p != cliente.partner_id]
        if sumar:
            cliente.call(PROYECTO, "message_subscribe", [proyecto_id], partner_ids=sumar)
        if quitar:
            cliente.call(PROYECTO, "message_unsubscribe", [proyecto_id], partner_ids=quitar)
    return detalle_proyecto(db, cliente, proyecto_id)


def ordenar_etapas(cliente: OdooCliente, proyecto_id: int, datos: ProyectoEtapas) -> list[TareaEtapaOut]:
    """Renames, adds and reorders the project's stages (sequence = position + 1). Every current stage must be in the
    list: none is deleted. A stage another project also uses is never renamed or reordered from here (it would change
    that project's board too); a stage that does not change is not written. Everything is checked before the first
    write."""
    _proyecto(cliente, proyecto_id, ["name"])  # 404 for a missing project, before creating stages for it
    leidas = {e["id"]: e for e in _etapas(cliente, proyecto_id, ("name", "fold", "sequence", "project_ids"))}
    actuales = {i: e.get("name") or "" for i, e in leidas.items()}
    ids = [e.id for e in datos.etapas if e.id is not None]
    if len(ids) != len(set(ids)):
        raise EtapaRepetida()
    if any(i not in actuales for i in ids):
        raise EtapaDeOtroProyecto()
    if set(actuales) - set(ids):
        raise EtapaOmitida()
    escrituras: list[tuple[int, dict[str, Any]]] = []
    for secuencia, etapa in enumerate(datos.etapas, start=1):
        if etapa.id is None:
            continue
        valores: dict[str, Any] = {}
        if leidas[etapa.id].get("sequence") != secuencia:
            valores["sequence"] = secuencia
        if etapa.nombre != actuales[etapa.id]:
            valores["name"] = etapa.nombre
        if valores:
            if set(leidas[etapa.id].get("project_ids") or [proyecto_id]) - {proyecto_id}:
                raise EtapaCompartida()
            escrituras.append((etapa.id, valores))
    escribir = dict(escrituras)
    for secuencia, etapa in enumerate(datos.etapas, start=1):
        if etapa.id is None:
            cliente.call(
                ETAPA, "create", {"name": etapa.nombre, "sequence": secuencia, "project_ids": [(4, proyecto_id)]}
            )
        elif etapa.id in escribir:
            cliente.call(ETAPA, "write", [etapa.id], escribir[etapa.id])
    return _etapas_out(_etapas(cliente, proyecto_id))
