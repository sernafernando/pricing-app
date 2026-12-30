from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict
from typing import List, Optional
from datetime import datetime
from app.api.deps import get_current_user, require_permiso
from app.api.endpoints._permisos_barrido import PERMISO_BANLIST
from app.core.database import get_db
from app.models.usuario import Usuario, RolUsuario
from app.models.producto_banlist import ProductoBanlist
from app.models.producto import ProductoERP
from app.services.permisos_service import PermisosService
import re

router = APIRouter()

# Who may add a product: the roles the Productos and Tienda screens offer "Agregar a banlist" to, or the permission
# that opens the Banlist page (its products tab adds too).
# The user's role (`rol_codigo`, from `rol_id`), never the deprecated `rol` column, which can hold stale data.
ROLES_BANEAR = ("ADMIN", "SUPERADMIN")
PERMISO_BANEAR = "admin.gestionar_mla_banlist"


def _productos_con_ean(db: Session, ean: str) -> List[ProductoERP]:
    """The products with this EAN. `productos_erp` has no EAN column: GBP keeps it in the product code, some with spaces
    at the edges."""
    return db.query(ProductoERP).filter(func.trim(ProductoERP.codigo) == ean).order_by(ProductoERP.item_id).all()


def _banear(db: Session, producto: ProductoERP, motivo: Optional[str], usuario_id: int) -> Optional[str]:
    """Ban the product by item id, the ban every product list reads. Returns its description for the answer, or None when
    it was already banned."""
    existe = db.query(ProductoBanlist).filter(ProductoBanlist.item_id == producto.item_id).first()
    if existe and existe.activo:
        return None
    descripcion = producto.descripcion[:50] if producto.descripcion else ""
    if existe:
        existe.activo = True
        existe.motivo = motivo
        existe.usuario_id = usuario_id
        descripcion += " (reactivado)"
    else:
        db.add(ProductoBanlist(item_id=producto.item_id, motivo=motivo, activo=True, usuario_id=usuario_id))
    db.flush()  # the same product again in this request (by id and by EAN) finds this ban
    return descripcion


class ProductoBanlistCreate(BaseModel):
    item_ids: Optional[str] = None  # IDs separados por comas/espacios/saltos
    eans: Optional[str] = None  # EANs separados por comas/espacios/saltos
    motivo: Optional[str] = None


class ProductoBanlistResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    item_id: Optional[int]
    ean: Optional[str]
    codigo: Optional[str]
    descripcion: Optional[str]
    motivo: Optional[str]
    fecha_creacion: datetime
    activo: bool
    usuario_nombre: Optional[str]


@router.get(
    "/producto-banlist",
    dependencies=[Depends(require_permiso(PERMISO_BANLIST))],
    response_model=List[ProductoBanlistResponse],
)
def listar_banlist(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    """Lista todos los productos baneados"""
    productos = db.query(ProductoBanlist).filter(ProductoBanlist.activo == True).all()

    resultado = []
    for prod in productos:
        # Buscar info del producto en ERP
        producto_erp = None
        if prod.item_id:
            producto_erp = db.query(ProductoERP).filter(ProductoERP.item_id == prod.item_id).first()
        elif prod.ean:
            producto_erp = next(iter(_productos_con_ean(db, prod.ean)), None)

        # Buscar usuario que baneó
        usuario_nombre = None
        if prod.usuario_id:
            usuario = db.query(Usuario).filter(Usuario.id == prod.usuario_id).first()
            if usuario:
                usuario_nombre = usuario.nombre

        resultado.append(
            {
                "id": prod.id,
                "item_id": prod.item_id,
                "ean": prod.ean,
                "codigo": producto_erp.codigo if producto_erp else None,
                "descripcion": producto_erp.descripcion if producto_erp else None,
                "motivo": prod.motivo,
                "fecha_creacion": prod.fecha_creacion,
                "activo": prod.activo,
                "usuario_nombre": usuario_nombre,
            }
        )

    return resultado


@router.post("/producto-banlist")
def agregar_a_banlist(
    datos: ProductoBanlistCreate, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """Agrega uno o múltiples productos a la banlist por item_id o EAN.

    Solo ADMIN/SUPERADMIN o quien tenga `admin.gestionar_mla_banlist`; cualquier otro recibe 403 y no se escribe nada.
    """
    if current_user.rol_codigo not in ROLES_BANEAR and not PermisosService(db).tiene_permiso(
        current_user, PERMISO_BANEAR
    ):
        raise HTTPException(403, "No tenés permiso para agregar productos a la banlist")

    agregados = []
    duplicados = []
    no_encontrados = []

    # Procesar item_ids
    if datos.item_ids:
        ids_input = re.split(r"[,\s\n]+", datos.item_ids)

        for id_input in ids_input:
            if not id_input.strip():
                continue

            try:
                item_id = int(id_input.strip())
            except ValueError:
                no_encontrados.append(f"ID inválido: {id_input}")
                continue

            # Verificar que el producto existe en ERP
            producto_erp = db.query(ProductoERP).filter(ProductoERP.item_id == item_id).first()
            if not producto_erp:
                no_encontrados.append(f"Item ID {item_id} no encontrado en ERP")
                continue

            descripcion = _banear(db, producto_erp, datos.motivo, current_user.id)
            if descripcion is None:
                duplicados.append(f"Item ID {item_id}")
            else:
                agregados.append(f"Item ID {item_id} - {descripcion}")

    # Procesar EANs
    if datos.eans:
        eans_input = re.split(r"[,\s\n]+", datos.eans)

        for ean_input in eans_input:
            ean = ean_input.strip()
            if not ean:
                continue

            productos = _productos_con_ean(db, ean)
            if not productos:
                no_encontrados.append(f"EAN {ean} no encontrado en ERP")

            for producto_erp in productos:
                descripcion = _banear(db, producto_erp, datos.motivo, current_user.id)
                if descripcion is None:
                    duplicados.append(f"EAN {ean}")
                else:
                    agregados.append(f"EAN {ean} - {descripcion}")

    db.commit()

    return {
        "mensaje": "Productos procesados",
        "agregados": agregados,
        "duplicados": duplicados,
        "no_encontrados": no_encontrados,
        "total_agregados": len(agregados),
    }


@router.delete("/producto-banlist/{producto_id}")
def eliminar_de_banlist(
    producto_id: int, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)
):
    """Elimina un producto de la banlist (solo admin/superadmin)"""
    if current_user.rol not in [RolUsuario.ADMIN, RolUsuario.SUPERADMIN]:
        raise HTTPException(403, "Solo administradores pueden eliminar de la banlist")

    producto = db.query(ProductoBanlist).filter(ProductoBanlist.id == producto_id).first()
    if not producto:
        raise HTTPException(404, "Producto no encontrado en banlist")

    identificador = f"Item ID {producto.item_id}" if producto.item_id else f"EAN {producto.ean}"

    # Eliminar físicamente de la base de datos
    db.delete(producto)
    db.commit()

    return {"mensaje": f"Producto {identificador} eliminado de la banlist"}
