from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_, text

from app.core.database import get_db
from app.models.cur_exch_history import CurExchHistory
from app.models.producto import ProductoERP
from app.models.usuario import Usuario
from app.api.deps import get_current_user, require_algun_permiso
from app.api.endpoints.offsets_ganancia._permisos import (
    PERMISOS_BUSCAR_CATALOGO,
    PERMISOS_BUSCAR_PRODUCTOS_ERP,
    PERMISOS_LECTURA,
)
from app.api.endpoints.rentabilidad_schemas import ProductoBusqueda
from app.services.permisos_service import PermisosService
from app.services.pm_scope import aplicar_filtro_marcas_pm

router = APIRouter()

# Who reads the product's cost in `/buscar-productos-erp` (metricas-vendedor-scope, 09/12): the cost permission and
# the screens that read it: the cost editor (`ModalEditarCosto`: Dashboard por fuera, Operaciones por fuera), the
# Tienda markups setup (`SetupMarkups`) and the manual remito of Envíos Flex (`ModalRemitoManual`, its unit price).
# Everyone else (Publicaciones ML, the product picker of Operaciones por fuera) only looks products up.
COSTO_ERP = (
    "productos.ver_costos",
    "ventas.editar_costo",
    "ventas_fuera.subir_pdf",
    "productos.gestionar_markups_tienda",
    "documentos.imprimir",
)


@router.get("/tipo-cambio-hoy", dependencies=[Depends(require_algun_permiso(PERMISOS_LECTURA))])
def obtener_tipo_cambio(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    """Obtiene el tipo de cambio USD/ARS más reciente (primero tipo_cambio, fallback CurExchHistory)"""
    from app.models.tipo_cambio import TipoCambio

    # Primero intentar con tipo_cambio
    tc = db.query(TipoCambio).filter(TipoCambio.moneda == "USD").order_by(TipoCambio.fecha.desc()).first()
    if tc and tc.venta:
        return {"tipo_cambio": float(tc.venta), "fecha": tc.fecha.isoformat() if tc.fecha else None}

    # Fallback a CurExchHistory
    tipo_cambio = db.query(CurExchHistory).order_by(CurExchHistory.ceh_cd.desc()).first()

    if tipo_cambio:
        return {
            "tipo_cambio": float(tipo_cambio.ceh_exchange),
            "fecha": tipo_cambio.ceh_cd.isoformat() if tipo_cambio.ceh_cd else None,
        }

    return {"tipo_cambio": 1000.0, "fecha": None}  # Default fallback


@router.get("/buscar-productos-erp", dependencies=[Depends(require_algun_permiso(PERMISOS_BUSCAR_PRODUCTOS_ERP))])
def buscar_productos_erp(
    q: str = Query(..., min_length=2, description="Buscar por código o descripción"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Busca productos en productos_erp por código o descripción, con costo actual (solo con `COSTO_ERP`)."""
    query = """
    SELECT
        p.item_id,
        p.codigo,
        p.descripcion,
        p.marca,
        p.costo,
        p.moneda_costo
    FROM productos_erp p
    WHERE (p.codigo ILIKE :buscar OR p.descripcion ILIKE :buscar)
    ORDER BY p.codigo
    LIMIT 50
    """

    result = db.execute(text(query), {"buscar": f"%{q}%"}).fetchall()
    permisos = PermisosService(db)
    ve_costo = any(permisos.tiene_permiso(current_user, codigo) for codigo in COSTO_ERP)

    return [
        {
            "item_id": r.item_id,
            "codigo": r.codigo or str(r.item_id),
            "descripcion": r.descripcion or "",
            "marca": r.marca,
            "costo_unitario": float(r.costo) if ve_costo and r.costo else None,
            "moneda_costo": r.moneda_costo if ve_costo else None,
        }
        for r in result
    ]


@router.get(
    "/buscar-productos-catalogo",
    response_model=List[ProductoBusqueda],
    dependencies=[Depends(require_algun_permiso(PERMISOS_BUSCAR_CATALOGO))],
)
def buscar_productos_catalogo(
    q: str = Query(..., min_length=2, description="Buscar por código (EAN) o descripción"),
    pm_ids: Optional[str] = Query(None, description="IDs de PMs separados por coma (solo full-view)"),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Busca productos en el catálogo (`productos_erp`) por código o descripción,
    SIN importar si tuvieron ventas o stock.

    Usado por el modal de offsets (los 3 canales), donde hay que poder aplicar un
    offset a cualquier producto vigente, no solo a los vendidos en el período.
    Respeta el scope de PM del usuario (un PM solo ve sus marcas asignadas).
    """
    query = db.query(
        ProductoERP.item_id,
        ProductoERP.codigo,
        ProductoERP.descripcion,
        ProductoERP.marca,
        ProductoERP.categoria,
    ).filter(
        ProductoERP.activo.is_(True),
        or_(ProductoERP.codigo.ilike(f"%{q}%"), ProductoERP.descripcion.ilike(f"%{q}%")),
    )

    query = aplicar_filtro_marcas_pm(
        query, current_user, db, pm_ids, marca_col=ProductoERP.marca, categoria_col=ProductoERP.categoria
    )

    resultados = query.distinct().order_by(ProductoERP.codigo).limit(50).all()

    return [
        ProductoBusqueda(
            item_id=r.item_id,
            codigo=r.codigo or str(r.item_id),
            descripcion=r.descripcion or "",
            marca=r.marca,
            categoria=r.categoria,
        )
        for r in resultados
        if r.item_id
    ]
