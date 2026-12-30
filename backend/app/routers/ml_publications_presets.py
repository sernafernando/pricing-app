"""Router: Publicaciones ML, Métricas ML and Tienda column layouts and presets (S2 storage, S3, S4; Métricas: L60/L61;
Tienda: handoffs/tienda-a-pubml-plan.md P1).

- `GET /ml-publications/layouts/{vista}`: the caller's layout of that view, `{columns, preset_activo_id}`; nulls
  when nothing is saved, and a remembered preset the caller can no longer see reads as null.
- `PUT /ml-publications/layouts/{vista}`: saves it (one row per user and view). `preset_activo_id` must be a preset
  of the same view the caller can see (404 otherwise). "Restablecer" = `{columns: null, preset_activo_id: null}`.
- `GET /ml-publications/presets?vista=X`: the caller's personal presets plus every shared one of that view, shared
  first, then by name. `vista` may repeat (`?vista=producto&vista=agrupado`): one list of those views, each preset
  with its own `vista`, and the caller needs every view asked. `editable` = own personal, or shared and the caller has the view's shared presets' permission
  (`ml_publicaciones.presets_compartidos`, `ml_metricas.presets_compartidos` for `metricas`,
  `tienda.presets_compartidos` for `tienda`).
- `POST /ml-publications/presets` (201), `PUT /ml-publications/presets/{id}`, `DELETE /ml-publications/presets/{id}`
  (204). Another user's personal preset does not exist for the caller (404); a shared one is written only with
  the view's shared presets' permission (403). A name already used in that view by the same owner (personal) or by
  another shared preset, case-insensitive, is 409; "Predeterminado" is the built-in preset's name, also 409.
  Deleting a preset nulls the layouts remembering it.

Access to each view is its screen's: `PERMISOS_PUBLICACIONES_ML` for the Publicaciones ML views, `ml_metricas.ver` or
`ventas_fuera.ver_metricas_pdf` for `metricas`, `productos.ver_tienda` for `tienda`,
`ventas_fuera.ver_metricas_pdf` only for `metricas_clientes`, `whatsapp.ver` for `whatsapp` (the inbox's sections) and
`whatsapp_ventana` (its floating window, yes or no),
`ml_publicaciones.ver_auditoria_stock` alone for `auditoria` (403). Payloads are validated by `app.schemas.ml_publicaciones_presets`
(422, nothing stored) and kept opaquely: the backend never interprets the saved filters.
"""

from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso
from app.core.constants import PERMISOS_PUBLICACIONES_ML
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.models.logistica import Logistica
from app.models.ml_publicaciones_preset import MlPublicacionesLayout, MlPublicacionesPreset
from app.models.usuario import Usuario
from app.schemas.ml_publicaciones_presets import (
    LayoutBody,
    PresetCreate,
    PresetItem,
    PresetUpdate,
    PresetVista,
    Vista,
)
from app.services.permisos_service import PermisosService

router = APIRouter(prefix="/ml-publications", tags=["ml-publications-presets"])

PERMISO_PRESETS_COMPARTIDOS = "ml_publicaciones.presets_compartidos"
PERMISO_AUDITORIA_STOCK = "ml_publicaciones.ver_auditoria_stock"
VISTA_AUDITORIA = "auditoria"
NOMBRE_RESERVADO = "predeterminado"  # the built-in preset (the view's defaults), lives only in the frontend

# Métricas ML's board (`/metricas-ml`): opened through ML or through the PDF sales, like its route.
VISTA_METRICAS = "metricas"
PERMISOS_METRICAS_ML = ["ml_metricas.ver", "ventas_fuera.ver_metricas_pdf"]
PERMISO_PRESETS_COMPARTIDOS_METRICAS = "ml_metricas.presets_compartidos"

# Tienda's product table (`/tienda`), opened with its route's permission.
VISTA_TIENDA = "tienda"
PERMISOS_TIENDA = ["productos.ver_tienda"]
PERMISO_PRESETS_COMPARTIDOS_TIENDA = "tienda.presets_compartidos"

# The Métricas por fuera "Clientes" ranking (metricas-fuera-ranking-clientes L3: its column widths per user): the por
# fuera screen only, like the view itself (its data is canal=fuera).
VISTA_METRICAS_CLIENTES = "metricas_clientes"
PERMISOS_METRICAS_CLIENTES = ["ventas_fuera.ver_metricas_pdf"]

# The WhatsApp inbox (`/whatsapp`): only its sections' order and widths per user (owner 04/12). It has no presets:
# `PresetVista` leaves it out, so the presets endpoints refuse it (422) and no shared-presets permission applies.
VISTA_WHATSAPP = "whatsapp"
PERMISOS_WHATSAPP = ["whatsapp.ver"]
# Whether a chat opens in the floating window (owner 30/12), apart from the inbox's sections: "Restablecer" there does
# not touch it.
VISTA_WHATSAPP_VENTANA = "whatsapp_ventana"
# Preparación → Etiquetas ML: the tab's permission opens its presets; they are shared only and written with the
# config permission of the labels (etiquetas-presets-mensajeria S1).
VISTA_ETIQUETAS_ML = "etiquetas_ml"
PERMISOS_ETIQUETAS_ML = ["preparacion.etiquetas_ml"]
PERMISO_PRESETS_ETIQUETAS_ML = "envios_flex.config"
# Views whose presets are shared only: nobody saves a personal one.
VISTAS_SOLO_COMPARTIDAS = frozenset({VISTA_ETIQUETAS_ML})
# Etiquetas ML's preset param holding the mensajería (a `logisticas` id) assigned at print time.
PARAM_MENSAJERIA = "mensajeria"

# The Métricas screens' panels (metricas-auditoria S7: "TODOS los paneles sean ocultables y movibles"): each user's
# order of the panels, the ones removed (`visibility` false) and the ones folded (`plegados`). Layout only, no presets.
VISTA_PANELES_METRICAS = "paneles_metricas"
VISTA_PANELES_TIENDA_NUBE = "paneles_tienda_nube"
# Métricas' panels: every permission that opens `/metricas-ml`, the old dashboard's included (metricas-auditoria S7).
# Métricas ML also opens with the stock audit's permission alone, showing only its panels (metricas-auditoria S2).
PERMISOS_PANELES_METRICAS = [*PERMISOS_METRICAS_ML, "ventas_ml.ver_dashboard", "ml_publicaciones.ver_auditoria_stock"]
PERMISOS_PANELES_TIENDA_NUBE = ["ventas_tn.ver_dashboard"]
VISTA_PANELES_VENTAS_FUERA = "paneles_ventas_fuera"
PERMISOS_PANELES_VENTAS_FUERA = ["ventas_fuera.ver_dashboard"]
VISTA_PANELES_TPLINK = "paneles_tplink"
PERMISOS_PANELES_TPLINK = ["dashboard_tplink.ver"]

# Each screen's views: the permissions that open them and the one that writes their shared presets. A view not
# listed here is a Publicaciones ML one.
_PANTALLAS = {
    VISTA_METRICAS: (PERMISOS_METRICAS_ML, PERMISO_PRESETS_COMPARTIDOS_METRICAS),
    VISTA_TIENDA: (PERMISOS_TIENDA, PERMISO_PRESETS_COMPARTIDOS_TIENDA),
    VISTA_METRICAS_CLIENTES: (PERMISOS_METRICAS_CLIENTES, PERMISO_PRESETS_COMPARTIDOS_METRICAS),
    VISTA_WHATSAPP: (PERMISOS_WHATSAPP, None),  # no presets: never asked for a shared-presets permission
    VISTA_WHATSAPP_VENTANA: (PERMISOS_WHATSAPP, None),
    VISTA_ETIQUETAS_ML: (PERMISOS_ETIQUETAS_ML, PERMISO_PRESETS_ETIQUETAS_ML),
    VISTA_PANELES_METRICAS: (PERMISOS_PANELES_METRICAS, None),
    VISTA_PANELES_TIENDA_NUBE: (PERMISOS_PANELES_TIENDA_NUBE, None),
    VISTA_PANELES_VENTAS_FUERA: (PERMISOS_PANELES_VENTAS_FUERA, None),
    VISTA_PANELES_TPLINK: (PERMISOS_PANELES_TPLINK, None),
    # The Auditoría lives in Métricas ML (metricas-auditoria): its own permission opens its view, no Publicaciones ML
    # permission needed; its shared presets keep Publicaciones ML's permission.
    VISTA_AUDITORIA: ([PERMISO_AUDITORIA_STOCK], PERMISO_PRESETS_COMPARTIDOS),
}
_PUBLICACIONES_ML = (PERMISOS_PUBLICACIONES_ML, PERMISO_PRESETS_COMPARTIDOS)

# Every endpoint needs one of the screens; each view then needs its own (`_check_vista`).
screen_user = require_algun_permiso(
    [
        *PERMISOS_PUBLICACIONES_ML,
        *PERMISOS_METRICAS_ML,
        *PERMISOS_TIENDA,
        *PERMISOS_WHATSAPP,
        *PERMISOS_PANELES_METRICAS,
        *PERMISOS_PANELES_TIENDA_NUBE,
        *PERMISOS_PANELES_VENTAS_FUERA,
        *PERMISOS_PANELES_TPLINK,
        PERMISO_AUDITORIA_STOCK,
        *PERMISOS_ETIQUETAS_ML,
    ]
)


def _tiene(db: Session, user: Usuario, codigo: str) -> bool:
    return PermisosService(db).tiene_permiso(user, codigo)


def _forbidden(codigos: list[str]) -> Exception:
    return api_error(
        status.HTTP_403_FORBIDDEN, ErrorCode.INSUFFICIENT_PERMISSIONS, f"Permiso requerido: {' o '.join(codigos)}"
    )


def _check_vista(db: Session, user: Usuario, vista: str) -> None:
    """A view, its layout and its presets need its screen: Métricas ML's for `metricas`, Tienda's for `tienda`, its
    own permission for `auditoria`, Publicaciones ML's for the others."""
    screen = _PANTALLAS.get(vista, _PUBLICACIONES_ML)[0]
    if not PermisosService(db).tiene_algun_permiso(user, screen):
        raise _forbidden(screen)


def _permiso_compartidos(vista: str) -> Optional[str]:
    """The permission that writes the shared presets of `vista`: each screen has its own; None for a view without
    presets (the inbox)."""
    return _PANTALLAS.get(vista, _PUBLICACIONES_ML)[1]


def _check_compartidos(db: Session, user: Usuario, vista: str) -> None:
    codigo = _permiso_compartidos(vista)
    # Not reachable today (`PresetVista` already refuses the inbox view, 422); kept so a view without presets fails
    # closed if it is ever let through.
    if codigo is None:
        raise _forbidden(["presets de esta vista"])
    if not _tiene(db, user, codigo):
        raise _forbidden([codigo])


def _check_mensajeria(db: Session, vista: str, payload: Optional[dict]) -> None:
    """An Etiquetas ML preset's mensajería must be an active one of `logisticas` (422 otherwise): it is assigned to
    the printed shipments, so it is checked when it is saved, not first when printing."""
    if vista != VISTA_ETIQUETAS_ML or payload is None:
        return
    valor = (payload.get("params") or {}).get(PARAM_MENSAJERIA)
    if valor is None:
        return
    activa = (
        isinstance(valor, str)
        and re.fullmatch(r"[0-9]{1,9}", valor) is not None
        and db.query(Logistica.id).filter(Logistica.id == int(valor), Logistica.activa.is_(True)).first() is not None
    )
    if not activa:
        raise api_error(
            status.HTTP_422_UNPROCESSABLE_CONTENT, ErrorCode.VALIDATION_ERROR, "La mensajería no existe o está inactiva"
        )


def _is_visible(preset: MlPublicacionesPreset, user: Usuario) -> bool:
    """Shared presets are everyone's; a personal one only its owner's."""
    return preset.usuario_id is None or preset.usuario_id == user.id


def _not_found() -> Exception:
    return api_error(status.HTTP_404_NOT_FOUND, ErrorCode.NOT_FOUND, "Preset no encontrado")


def _visible_preset(db: Session, preset_id: int, user: Usuario) -> MlPublicacionesPreset:
    """The preset if the caller can see it; 404 when it does not exist or is another user's personal one."""
    preset = db.get(MlPublicacionesPreset, preset_id)
    if preset is None or not _is_visible(preset, user):
        raise _not_found()
    return preset


def _writable_preset(db: Session, preset_id: int, user: Usuario) -> MlPublicacionesPreset:
    """The preset if the caller may write it: visible (404), its view's permission and, if shared, the shared
    presets' permission (403)."""
    preset = _visible_preset(db, preset_id, user)
    _check_vista(db, user, preset.vista)
    if preset.usuario_id is None:
        _check_compartidos(db, user, preset.vista)
    return preset


def _name_taken() -> Exception:
    return api_error(status.HTTP_409_CONFLICT, ErrorCode.ALREADY_EXISTS, "Ya existe un preset con ese nombre")


def _check_nombre(
    db: Session, *, owner_id: Optional[int], vista: str, nombre: str, exclude_id: Optional[int] = None
) -> None:
    """409 when the name is the built-in one or already used, case-insensitive, by the same owner in that view
    (personal) or by another shared preset of that view (shared)."""
    if nombre.lower() == NOMBRE_RESERVADO:
        raise api_error(status.HTTP_409_CONFLICT, ErrorCode.ALREADY_EXISTS, "El nombre 'Predeterminado' está reservado")
    owner = MlPublicacionesPreset.usuario_id
    query = select(MlPublicacionesPreset.id).where(
        MlPublicacionesPreset.vista == vista,
        func.lower(MlPublicacionesPreset.nombre) == nombre.lower(),
        owner.is_(None) if owner_id is None else owner == owner_id,
    )
    if exclude_id is not None:
        query = query.where(MlPublicacionesPreset.id != exclude_id)
    if db.execute(query.limit(1)).first() is not None:
        raise _name_taken()


def _commit(db: Session) -> None:
    """Commit; a unique-name race lost to a concurrent write is the same 409."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise _name_taken() from None


def _item(preset: MlPublicacionesPreset, user: Usuario, puede_compartidos: bool) -> PresetItem:
    compartido = preset.usuario_id is None
    return PresetItem(
        id=preset.id,
        vista=preset.vista,
        nombre=preset.nombre,
        compartido=compartido,
        editable=puede_compartidos if compartido else preset.usuario_id == user.id,
        payload=preset.payload,
        updated_at=preset.updated_at,
    )


def _layout_row(db: Session, user: Usuario, vista: str) -> Optional[MlPublicacionesLayout]:
    return db.execute(
        select(MlPublicacionesLayout).where(
            MlPublicacionesLayout.usuario_id == user.id, MlPublicacionesLayout.vista == vista
        )
    ).scalar_one_or_none()


# ----------------------------------------------------------------------------------------------------------------
# Layouts
# ----------------------------------------------------------------------------------------------------------------


@router.get("/layouts/{vista}", response_model=LayoutBody)
def get_layout(vista: Vista, db: Session = Depends(get_db), user: Usuario = Depends(screen_user)) -> LayoutBody:
    """The caller's saved layout of `vista`: nulls when nothing is saved; a remembered preset that is gone or no
    longer visible to the caller reads as null."""
    _check_vista(db, user, vista)
    row = _layout_row(db, user, vista)
    if row is None:
        return LayoutBody()
    preset_id = row.preset_activo_id
    if preset_id is not None:
        preset = db.get(MlPublicacionesPreset, preset_id)
        if preset is None or preset.vista != vista or not _is_visible(preset, user):
            preset_id = None
    return LayoutBody(columns=row.column_layout, preset_activo_id=preset_id)


@router.put("/layouts/{vista}", response_model=LayoutBody)
def put_layout(
    vista: Vista, body: LayoutBody, db: Session = Depends(get_db), user: Usuario = Depends(screen_user)
) -> LayoutBody:
    """Save the caller's layout of `vista` (upsert). `preset_activo_id` must be a preset of `vista` the caller can
    see (404 otherwise). `{columns: null, preset_activo_id: null}` returns the view to its defaults."""
    _check_vista(db, user, vista)
    if body.preset_activo_id is not None:
        preset = _visible_preset(db, body.preset_activo_id, user)
        if preset.vista != vista:
            raise _not_found()
    column_layout = body.columns.model_dump() if body.columns is not None else None
    # Two concurrent requests can break the save at commit: another first save of this view inserted the row
    # (unique usuario + vista) -> save again as an update; or the remembered preset was deleted after the check
    # above (FK) -> 404, storing nothing, so no layout ever points at a missing preset.
    for _attempt in range(2):
        row = _layout_row(db, user, vista)
        if row is None:
            row = MlPublicacionesLayout(usuario_id=user.id, vista=vista)
            db.add(row)
        row.column_layout = column_layout
        row.preset_activo_id = body.preset_activo_id
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if body.preset_activo_id is not None and db.get(MlPublicacionesPreset, body.preset_activo_id) is None:
                raise _not_found() from None
    else:
        raise api_error(status.HTTP_409_CONFLICT, ErrorCode.ALREADY_EXISTS, "El layout cambió mientras se guardaba")
    return LayoutBody(columns=body.columns, preset_activo_id=body.preset_activo_id)


# ----------------------------------------------------------------------------------------------------------------
# Presets
# ----------------------------------------------------------------------------------------------------------------


@router.get("/presets", response_model=list[PresetItem])
def list_presets(
    vista: list[PresetVista] = Query(...), db: Session = Depends(get_db), user: Usuario = Depends(screen_user)
) -> list[PresetItem]:
    """The caller's personal presets of `vista` plus every shared one; shared first, then by name. `vista` may repeat
    (Publicaciones ML's single preset list: each preset carries its own `vista`); the caller needs every one asked."""
    vistas = list(dict.fromkeys(vista))
    for one in vistas:
        _check_vista(db, user, one)
    owner = MlPublicacionesPreset.usuario_id
    presets = (
        db.execute(
            select(MlPublicacionesPreset)
            .where(MlPublicacionesPreset.vista.in_(vistas), (owner.is_(None)) | (owner == user.id))
            .order_by(
                case((owner.is_(None), 0), else_=1),
                func.lower(MlPublicacionesPreset.nombre),
                MlPublicacionesPreset.id,
            )
        )
        .scalars()
        .all()
    )
    puede_compartidos = {one: _tiene(db, user, _permiso_compartidos(one)) for one in vistas}
    return [_item(preset, user, puede_compartidos[preset.vista]) for preset in presets]


@router.post("/presets", response_model=PresetItem, status_code=status.HTTP_201_CREATED)
def create_preset(
    body: PresetCreate, db: Session = Depends(get_db), user: Usuario = Depends(screen_user)
) -> PresetItem:
    """Create a personal preset of the caller, or a shared one (`compartido`, needs the shared presets' permission)."""
    _check_vista(db, user, body.vista)
    if body.vista in VISTAS_SOLO_COMPARTIDAS and not body.compartido:
        raise _forbidden([f"presets personales de {body.vista} (solo compartidos)"])
    if body.compartido:
        _check_compartidos(db, user, body.vista)
    owner_id = None if body.compartido else user.id
    _check_nombre(db, owner_id=owner_id, vista=body.vista, nombre=body.nombre)
    _check_mensajeria(db, body.vista, body.payload.model_dump())
    preset = MlPublicacionesPreset(
        usuario_id=owner_id,
        vista=body.vista,
        nombre=body.nombre,
        payload=body.payload.model_dump(),
        created_by=user.id,
    )
    db.add(preset)
    _commit(db)
    db.refresh(preset)
    return _item(preset, user, body.compartido)


@router.put("/presets/{preset_id}", response_model=PresetItem)
def update_preset(
    preset_id: int, body: PresetUpdate, db: Session = Depends(get_db), user: Usuario = Depends(screen_user)
) -> PresetItem:
    """Rename and/or overwrite a preset the caller may write (404 another user's personal one, 403 a shared one
    without the permission, 409 a taken or reserved name)."""
    preset = _writable_preset(db, preset_id, user)
    if body.nombre is not None:
        _check_nombre(db, owner_id=preset.usuario_id, vista=preset.vista, nombre=body.nombre, exclude_id=preset.id)
        preset.nombre = body.nombre
    if body.payload is not None:
        _check_mensajeria(db, preset.vista, body.payload.model_dump())
        preset.payload = body.payload.model_dump()
    _commit(db)
    db.refresh(preset)
    return _item(preset, user, preset.usuario_id is None)


@router.delete("/presets/{preset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_preset(preset_id: int, db: Session = Depends(get_db), user: Usuario = Depends(screen_user)) -> Response:
    """Delete a preset the caller may write (same 404/403 as the update); the layouts remembering it forget it."""
    preset = _writable_preset(db, preset_id, user)
    # The FK is ON DELETE SET NULL too; done here as well so the session never holds a stale reference.
    db.execute(
        update(MlPublicacionesLayout)
        .where(MlPublicacionesLayout.preset_activo_id == preset.id)
        .values(preset_activo_id=None)
        .execution_options(synchronize_session="fetch")
    )
    db.delete(preset)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
