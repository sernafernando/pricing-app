from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, joinedload
from typing import List, Optional
from app.core.database import get_db
from app.api.deps import get_current_user, require_algun_permiso, require_permiso
from app.api.endpoints._permisos_productos import PERMISOS_AUDITORIA_PRODUCTO, PERMISO_AUDITORIA
from app.models.usuario import Usuario
from app.models.auditoria import ENTIDAD_TN_PRODUCTO, Auditoria, TipoAccion, es_de_producto
from app.services.auditoria_costos import ocultas_para
from app.services.mail.bandeja import auditoria_visible
from app.services.whatsapp_accesos import auditoria_oculta
from app.services.whatsapp_bandeja import auditoria_sin_texto, sin_texto
from pydantic import BaseModel, ConfigDict
from datetime import datetime

router = APIRouter()


class AuditoriaResponse(BaseModel):
    id: int
    item_id: int
    usuario_nombre: str
    usuario_email: str
    tipo_accion: str
    valores_anteriores: Optional[dict]
    valores_nuevos: Optional[dict]
    fecha_cambio: datetime
    comentario: Optional[str] = None
    es_masivo: bool = False
    productos_afectados: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)


@router.get(
    "/productos/{producto_id}/auditoria",
    dependencies=[Depends(require_algun_permiso(PERMISOS_AUDITORIA_PRODUCTO))],
    response_model=List[AuditoriaResponse],
)
def obtener_auditoria_producto(
    producto_id: int,
    limit: Optional[int] = Query(None, ge=1, le=500, description="Rows per page (the panel tab); none: every row"),
    offset: int = Query(0, ge=0),
    mla: Optional[str] = Query(None, max_length=30, description="Only the rows naming this publication"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
) -> list[dict]:
    """A product's audit history, newest first: the old Productos "Historial de Cambios" and the "Auditoría" tab of
    the Publicaciones ML and Tienda panels (handoffs/auditoria-pestana-tarea.md). Without `limit` every row, as it
    always answered; with it one page from `offset`. `mla` keeps the rows whose values before or after name that
    publication (PxQ, ML links, shipping choice): the audit table has no publication column."""

    consulta = (
        db.query(Auditoria)
        .options(joinedload(Auditoria.usuario))
        .filter(Auditoria.item_id == producto_id, es_de_producto())
        .order_by(Auditoria.fecha.desc(), Auditoria.id.desc())
    )
    if mla:
        # Before or after: a shipping choice that stops following a publication names it only before.
        consulta = consulta.filter(
            or_(
                Auditoria.valores_nuevos["mla"].as_string() == mla,
                Auditoria.valores_anteriores["mla"].as_string() == mla,
            )
        )
    if offset:
        consulta = consulta.offset(offset)
    if limit is not None:
        consulta = consulta.limit(limit)
    auditorias = consulta.all()
    # The values the web hides from this caller (auditoria-costos-web-bug-tarea.md: see exactly what the web shows).
    ocultas = ocultas_para(db, current_user)

    resultado = []
    for aud in auditorias:
        resultado.append(
            {
                "id": aud.id,
                "item_id": aud.item_id,
                "usuario_nombre": aud.usuario.nombre,
                "usuario_email": aud.usuario.email,
                "tipo_accion": aud.tipo_accion,
                "valores_anteriores": ocultas.valores(aud.tipo_accion, aud.valores_anteriores),
                "valores_nuevos": ocultas.valores(aud.tipo_accion, aud.valores_nuevos),
                "fecha_cambio": aud.fecha,
                "comentario": aud.comentario,
                "es_masivo": bool(aud.es_masivo),
                "productos_afectados": aud.productos_afectados,
            }
        )

    return resultado


@router.get(
    "/auditoria/ultimos-cambios", dependencies=[Depends(require_permiso(PERMISO_AUDITORIA))], response_model=List[dict]
)
def obtener_ultimos_cambios(
    limit: int = 50, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """Obtiene los últimos N cambios de todos los productos. A Tienda Nube unpublish of a TN product linked to none of
    ours has no `item_id`, so it is listed by its entity (the TN product id) instead of being dropped."""

    from app.models.producto import ProductoERP

    tn_sin_producto = and_(
        Auditoria.tipo_accion == TipoAccion.TN_DESPUBLICAR,
        Auditoria.entidad_tipo == ENTIDAD_TN_PRODUCTO,
        Auditoria.item_id.is_(None),
    )
    auditorias = (
        db.query(Auditoria, ProductoERP)
        .outerjoin(ProductoERP, Auditoria.item_id == ProductoERP.item_id)
        .filter(or_(es_de_producto(), tn_sin_producto))
        .order_by(Auditoria.fecha.desc())
        .limit(limit)
        .all()
    )
    ocultas = ocultas_para(db, current_user)

    resultado = []
    for aud, producto in auditorias:
        registro = {
            "id": aud.id,
            "fecha_cambio": aud.fecha,
            "usuario_nombre": aud.usuario.nombre,
            "usuario_email": aud.usuario.email,
            "tipo_accion": aud.tipo_accion,
            "valores_anteriores": ocultas.valores(aud.tipo_accion, aud.valores_anteriores),
            "valores_nuevos": ocultas.valores(aud.tipo_accion, aud.valores_nuevos),
            "es_masivo": aud.es_masivo,
            "productos_afectados": aud.productos_afectados,
            "comentario": aud.comentario,
            "entidad_tipo": aud.entidad_tipo,
            "entidad_id": aud.entidad_id,
        }

        # Si hay producto asociado, agregar sus datos
        if aud.item_id is None and aud.entidad_tipo == ENTIDAD_TN_PRODUCTO:
            descripcion = f"Producto de Tienda Nube {aud.entidad_id} (sin producto vinculado)"
            registro.update({"item_id": None, "codigo": None, "descripcion": descripcion, "marca": None})
        elif producto:
            registro.update(
                {
                    "item_id": producto.item_id,
                    "codigo": producto.codigo,
                    "descripcion": producto.descripcion,
                    "marca": producto.marca,
                }
            )
        else:
            # Para cambios masivos
            registro.update({"item_id": None, "codigo": None, "descripcion": "Modificación masiva", "marca": None})

        resultado.append(registro)

    return resultado


class AuditoriaGeneralResponse(BaseModel):
    id: int
    item_id: Optional[int]
    usuario_id: int
    usuario_nombre: Optional[str]
    tipo_accion: str
    valores_anteriores: Optional[dict]
    valores_nuevos: Optional[dict]
    es_masivo: bool
    productos_afectados: Optional[int]
    comentario: Optional[str]
    fecha: datetime
    entidad_tipo: Optional[str] = None  # an action about another entity (`ENTIDAD_POR_TIPO`): its kind and id
    entidad_id: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)


class AuditoriaListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    registros: List[AuditoriaGeneralResponse]


@router.get(
    "/auditoria", dependencies=[Depends(require_permiso(PERMISO_AUDITORIA))], response_model=AuditoriaListResponse
)
def listar_auditoria_general(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    usuarios: Optional[str] = None,
    tipos_accion: Optional[str] = None,
    fecha_desde: Optional[str] = None,
    fecha_hasta: Optional[str] = None,
    item_id: Optional[int] = None,
    es_masivo: Optional[bool] = None,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Lista registros de auditoría general con filtros. Las filas de WhatsApp de un chat familiar solo las ve el
    dueño de su línea (handoffs/whatsapp-familiar-plan.md): el envío nombra la línea y el número del familiar. Las de mail (para, CC,
    asunto), solo quien lee ese buzón en Mail (`auditoria_visible`). El texto de
    un mensaje de WhatsApp editado, solo quien lee ese chat en la Bandeja: los demás ven la fila sin el texto."""

    query = (
        db.query(Auditoria, Usuario)
        .join(Usuario, Auditoria.usuario_id == Usuario.id)
        .filter(~auditoria_oculta(current_user.id), auditoria_visible(db, current_user))
    )

    if usuarios:
        usuarios_ids = [int(u) for u in usuarios.split(",")]
        query = query.filter(Auditoria.usuario_id.in_(usuarios_ids))

    if tipos_accion:
        tipos_list = tipos_accion.split(",")
        query = query.filter(Auditoria.tipo_accion.in_(tipos_list))

    if fecha_desde:
        try:
            fecha_desde_dt = datetime.strptime(fecha_desde, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            fecha_desde_dt = datetime.strptime(fecha_desde, "%Y-%m-%d")
        query = query.filter(Auditoria.fecha >= fecha_desde_dt)

    if fecha_hasta:
        try:
            fecha_hasta_dt = datetime.strptime(fecha_hasta, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            fecha_hasta_dt = datetime.strptime(fecha_hasta, "%Y-%m-%d")
            fecha_hasta_dt = fecha_hasta_dt.replace(hour=23, minute=59, second=59)
        query = query.filter(Auditoria.fecha <= fecha_hasta_dt)

    if item_id:
        query = query.filter(Auditoria.item_id == item_id)

    if es_masivo is not None:
        query = query.filter(Auditoria.es_masivo == es_masivo)

    query = query.order_by(Auditoria.fecha.desc())

    total = query.count()
    offset = (page - 1) * page_size
    results = query.offset(offset).limit(page_size).all()
    ocultas = ocultas_para(db, current_user)
    ocultar_texto = auditoria_sin_texto(db, current_user, [auditoria for auditoria, _ in results])

    def valores(auditoria: Auditoria, crudos: Optional[dict]) -> Optional[dict]:
        if auditoria.id in ocultar_texto:
            crudos = sin_texto(crudos)
        return ocultas.valores(auditoria.tipo_accion, crudos)

    registros = [
        AuditoriaGeneralResponse(
            id=auditoria.id,
            item_id=auditoria.item_id,
            usuario_id=auditoria.usuario_id,
            usuario_nombre=usuario.nombre,
            tipo_accion=auditoria.tipo_accion,
            valores_anteriores=valores(auditoria, auditoria.valores_anteriores),
            valores_nuevos=valores(auditoria, auditoria.valores_nuevos),
            es_masivo=auditoria.es_masivo,
            productos_afectados=auditoria.productos_afectados,
            comentario=auditoria.comentario,
            fecha=auditoria.fecha,
            entidad_tipo=auditoria.entidad_tipo,
            entidad_id=auditoria.entidad_id,
        )
        for auditoria, usuario in results
    ]

    return AuditoriaListResponse(total=total, page=page, page_size=page_size, registros=registros)


@router.get("/auditoria/tipos-accion", dependencies=[Depends(require_algun_permiso(PERMISOS_AUDITORIA_PRODUCTO))])
def listar_tipos_accion(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    """Lista todos los tipos de acción disponibles"""
    return {"tipos": [tipo.value for tipo in TipoAccion]}


@router.get("/auditoria/usuarios", dependencies=[Depends(require_algun_permiso(PERMISOS_AUDITORIA_PRODUCTO))])
def listar_usuarios_auditoria(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    """Lista usuarios que han realizado modificaciones"""
    usuarios = db.query(Usuario).join(Auditoria, Usuario.id == Auditoria.usuario_id).distinct().all()

    return {"usuarios": [{"id": u.id, "nombre": u.nombre, "email": u.email} for u in usuarios]}
