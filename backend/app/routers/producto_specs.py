"""Product specs ABM (abm-specs-productos S6): list, read and edit the technical specs of notebooks and PCs, read and
grow the normalized value lists, and re-pre-load one product.

Reading needs `productos.ver` (anyone who can see products); editing, adding list values and re-pre-loading need
`productos.editar_specs`. The logic lives in `app.services.producto_specs.store`. A notebook variant follows its base:
saving a base saves its variants, and a variant only takes by hand what its code fails to say. A person makes variants
follow their base, or stop, after seeing what changes (`app.services.producto_specs.seguir`). What a person saves is
fixed: the automatic load does not touch it until someone releases it (`app.services.producto_specs.fijar`).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_db
from app.models.usuario import Usuario
from app.services.permisos_service import PermisosService
from app.services.producto_specs import fijar, normalize, seguir, store
from app.services.producto_specs.campos import (
    CAMPOS,
    NOMBRES,
    NOTEBOOK,
    ORIGEN_BASE,
    ORIGEN_MANUAL,
    POR_NOMBRE,
    campos_de,
)
from app.services.producto_specs.familias import CAMPOS_DEL_CODIGO
from app.services.producto_specs.herencia import no_aplica

PERMISO_VER = "productos.ver"
PERMISO_EDITAR = "productos.editar_specs"

router = APIRouter(prefix="/producto-specs", tags=["Specs de productos"])

Tipo = Literal["notebook", "pc"]


def get_producto_specs_db(db: Session = Depends(get_db)) -> Session:
    """The session the spec tables are read and written through: the request's own. A separate dependency only so a
    test can point those tables at a Postgres store."""
    return db


class CampoInfo(BaseModel):
    nombre: str
    grupo: str
    etiqueta: str
    tipo: str
    unidad: Optional[str]
    minimo: Optional[float]
    maximo: Optional[float]
    decimales: int
    tipos_producto: list[str]


class FijoPor(BaseModel):
    usuario: Optional[str]  # None: the user was deleted
    fecha: datetime


class ValorCampo(BaseModel):
    campo: str
    grupo: str
    etiqueta: str
    valor: Any
    valor_base: Any = None  # in a variant that follows its base, the base's value
    origen: Optional[str]  # one of campos.ORIGENES (`base` and empty: no aplica there); None: empty and never set
    # Who fixed a `manual` field, which the automatic load never touches; None when there is no record of it.
    fijo: Optional[FijoPor] = None
    fijo_en_la_base: bool = False  # in a variant, a field it takes from its base, where it is fixed


class VarianteDe(BaseModel):
    """The base of a notebook variant and what can be loaded by hand in it."""

    item_id: int
    codigo: Optional[str]
    sufijo: Optional[str]  # None: the base comes from the combo, not from the code
    entendido: bool
    contradice: bool  # its code says Windows and its GBP title FreeDOS
    hereda: bool  # false: a product older than the rule, until its list is approved
    editables: list[str]


class VarianteInfo(BaseModel):
    item_id: int
    codigo: Optional[str]
    descripcion: Optional[str]
    sufijo: Optional[str]
    entendido: bool
    contradice: bool
    hereda: bool
    nombra: list[str]  # the fields its code names
    fijos: list[str]  # the fields a correction of the base does not change
    faltan: list[str]  # the fields a person has to load: its code does not settle them
    ram_gb: Optional[int]
    disco_gb: Optional[int]
    so_nombre: Optional[str]
    so_edicion: Optional[str]


class ProductoSpecsResponse(BaseModel):
    item_id: int
    tipo: str
    codigo: Optional[str]
    descripcion: Optional[str]
    marca: Optional[str]
    campos: list[ValorCampo]
    completos: int  # fields with a value or marked as not applying
    total: int
    fuente_mla: Optional[str]
    precargado_at: Optional[datetime]
    updated_at: Optional[datetime]
    can_edit: bool
    variante_de: Optional[VarianteDe] = None
    variantes: list[VarianteInfo] = Field(default_factory=list)
    avisos: list[str] = Field(default_factory=list)  # a base whose title says another processor or system


class ListaItem(BaseModel):
    item_id: int
    tipo: str
    codigo: Optional[str]
    descripcion: Optional[str]
    marca: Optional[str]
    stock: Optional[int]
    completos: int
    total: int
    updated_at: Optional[datetime]


class ListaResponse(BaseModel):
    total: int
    items: list[ListaItem]


class EditarRequest(BaseModel):
    """`valores`: fields set by hand (`manual`). `no_aplica`: true marks a field as not applying to the product (empty,
    complete, never pre-loaded); false clears that mark."""

    model_config = ConfigDict(extra="forbid")
    valores: dict[str, Optional[Any]] = Field(default_factory=dict)
    no_aplica: dict[str, bool] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _algo_que_cambiar(self) -> "EditarRequest":
        if not self.valores and not self.no_aplica:
            raise ValueError("Nada que cambiar: valores o no_aplica")
        return self


class CambioPrevio(BaseModel):
    campo: str
    grupo: str
    etiqueta: str
    hoy: Any
    nuevo: Any  # null: the value is lost
    origen_hoy: Optional[str]
    origen: Optional[str]  # `codigo`, `base`, or its own source where the base is empty


class VariantePrevia(BaseModel):
    item_id: int
    codigo: Optional[str]
    pedida: bool  # false: it follows its base already, and changes because that base does
    bloqueo: Optional[Literal["sobrante", "sin_entender"]]  # why it cannot follow its base
    cambios: list[CambioPrevio]


class HerenciaPreviaResponse(BaseModel):
    codigo: str  # what a confirmation sends back: it only applies while this is still what would change
    variantes: list[VariantePrevia]


class HerenciaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seguir: list[int] = Field(default_factory=list, max_length=200)
    dejar: list[int] = Field(default_factory=list, max_length=200)
    codigo: Optional[str] = Field(None, max_length=20)

    @model_validator(mode="after")
    def _algo_que_cambiar(self) -> "HerenciaRequest":
        if not self.seguir and not self.dejar:
            raise ValueError("Nada que cambiar: seguir o dejar")
        return self


class HerenciaEvento(BaseModel):
    id: int
    fecha: datetime
    usuario: Optional[str]
    siguen: list[str]  # codes
    dejan: list[str]
    deshace: bool
    se_puede_deshacer: bool


class SoltarRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    campo: str = Field(min_length=1, max_length=40)


class ValorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    valor: str = Field(min_length=1, max_length=200)


def _can_edit(db: Session, user: Usuario) -> bool:
    return PermisosService(db).tiene_permiso(user, PERMISO_EDITAR)


def _response(prod: store.Producto, row: Optional[dict], can_edit: bool) -> ProductoSpecsResponse:
    row = row or {}
    origenes = row.get("origenes") or {}
    campos = [
        ValorCampo(
            campo=c.nombre,
            grupo=c.grupo,
            etiqueta=c.etiqueta,
            valor=store.numero_json(row.get(c.nombre)),
            origen=origenes.get(c.nombre),
        )
        for c in campos_de(prod.tipo)
    ]
    return ProductoSpecsResponse(
        item_id=prod.item_id,
        tipo=prod.tipo,
        codigo=prod.codigo,
        descripcion=prod.descripcion,
        marca=prod.marca,
        campos=campos,
        completos=sum(1 for c in campos if c.valor is not None or no_aplica(c.valor, c.origen)),
        total=len(campos),
        fuente_mla=row.get("fuente_mla"),
        precargado_at=row.get("precargado_at"),
        updated_at=row.get("updated_at"),
        can_edit=can_edit,
    )


def _avisos(prod: store.Producto, row: dict) -> list[str]:
    """What the base's own title contradicts: a mistake there reaches every variant."""
    out = []
    titulo = (prod.descripcion or "").upper()
    modelo = row.get("cpu_modelo")
    numero = re.search(r"\d{2,}", modelo or "")
    if titulo and numero and numero.group(0) not in titulo:
        out.append(f"El título no nombra el procesador {modelo}")
    sistema = normalize.nombre_erp_specs(prod.descripcion, prod.tipo).get("so_nombre")
    if sistema and row.get("so_nombre") and sistema != row["so_nombre"]:
        out.append(f"El título dice {sistema} y acá figura {row['so_nombre']}")
    return out


def _con_familia(db: Session, prod: store.Producto, row: Optional[dict], response: ProductoSpecsResponse) -> None:
    if prod.tipo != NOTEBOOK:
        return
    row = row or {}
    base, variantes = store.leer_familia(db, prod.item_id)
    if base is not None:
        base_prod, vinculo = base
        hereda = row.get("hereda", True)
        response.variante_de = VarianteDe(
            item_id=base_prod.item_id,
            codigo=base_prod.codigo,
            sufijo=vinculo.sufijo,
            entendido=vinculo.dice is not None,
            contradice=vinculo.contradice(normalize.titulo_freedos(prod.descripcion)),
            hereda=hereda,
            editables=store.editables(prod, vinculo, hereda),
        )
        if hereda:
            fila = store.filas(db, [base_prod.item_id]).get(base_prod.item_id, {})
            origenes = fila.get("origenes") or {}
            for campo in response.campos:
                campo.valor_base = store.numero_json(fila.get(campo.campo))
                campo.fijo_en_la_base = campo.origen == ORIGEN_BASE and origenes.get(campo.campo) == ORIGEN_MANUAL
    response.variantes = [
        VarianteInfo(
            item_id=v.producto.item_id,
            codigo=v.producto.codigo,
            descripcion=v.producto.descripcion,
            sufijo=v.vinculo.sufijo,
            entendido=v.vinculo.dice is not None,
            hereda=v.hereda,
            nombra=v.nombra,
            fijos=v.fijos,
            contradice=v.contradice,
            faltan=v.faltan,
            **{c: v.row.get(c) for c in CAMPOS_DEL_CODIGO},
        )
        for v in variantes
    ]
    if variantes:
        response.avisos = _avisos(prod, row)


def _read(store_db: Session, item_id: int, can_edit: bool) -> ProductoSpecsResponse:
    try:
        prod, row = store.leer(store_db, item_id)
    except store.ProductoNoEncontrado:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El producto no es una notebook ni una PC") from None
    response = _response(prod, row, can_edit)
    por = fijar.fijos(store_db, item_id, row or {})
    for campo in response.campos:
        if (fijo := por.get(campo.campo)) is not None:
            campo.fijo = FijoPor(usuario=fijo.usuario, fecha=fijo.fecha)
    _con_familia(store_db, prod, row, response)
    return response


def _campo(campo: str) -> str:
    if campo not in POR_NOMBRE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Campo desconocido: {campo}")
    return campo


@router.get("/campos", response_model=list[CampoInfo])
def listar_campos(_user: Usuario = Depends(require_permiso(PERMISO_VER))):
    return [
        CampoInfo(
            nombre=c.nombre,
            grupo=c.grupo,
            etiqueta=c.etiqueta,
            tipo=c.tipo,
            unidad=c.unidad,
            minimo=float(c.minimo) if c.minimo is not None else None,
            maximo=float(c.maximo) if c.maximo is not None else None,
            decimales=c.decimales,
            tipos_producto=[t for t in ("notebook", "pc") if c.aplica(t)],
        )
        for c in CAMPOS
    ]


@router.get("/marcas", response_model=list[str])
def listar_marcas(
    tipo: Optional[Tipo] = None,
    _user: Usuario = Depends(require_permiso(PERMISO_VER)),
    store_db: Session = Depends(get_producto_specs_db),
):
    return store.marcas(store_db, tipo)


@router.get("/valores/{campo}", response_model=list[Any])
def listar_valores(
    campo: str,
    _user: Usuario = Depends(require_permiso(PERMISO_VER)),
    store_db: Session = Depends(get_producto_specs_db),
):
    return store.valores(store_db, _campo(campo))


@router.post("/valores/{campo}", status_code=status.HTTP_201_CREATED)
def agregar_valor(
    campo: str,
    body: ValorRequest,
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
) -> dict:
    try:
        valor = store.agregar_valor(store_db, _campo(campo), body.valor, user.id)
    except store.ValorNoValido as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.detalle) from None
    store_db.commit()
    return {"campo": campo, "valor": valor}


@router.get("", response_model=ListaResponse)
def listar(
    tipo: Optional[Tipo] = None,
    marca: Optional[str] = None,
    incompletos: bool = False,
    q: Optional[str] = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    _user: Usuario = Depends(require_permiso(PERMISO_VER)),
    store_db: Session = Depends(get_producto_specs_db),
):
    total, rows = store.listar(
        store_db, tipo=tipo, marca=marca, incompletos=incompletos, q=q, limit=limit, offset=offset
    )
    return ListaResponse(total=total, items=[ListaItem(**row) for row in rows])


@router.get("/{item_id}", response_model=ProductoSpecsResponse)
def leer(
    item_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_VER)),
    db: Session = Depends(get_db),
    store_db: Session = Depends(get_producto_specs_db),
):
    return _read(store_db, item_id, _can_edit(db, user))


@router.put("/{item_id}", response_model=ProductoSpecsResponse)
def editar(
    body: EditarRequest,
    item_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    unknown = sorted((set(body.valores) | set(body.no_aplica)) - set(NOMBRES))
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Campos desconocidos: {', '.join(unknown)}")
    try:
        fijar.editar(store_db, item_id, body.valores, user.id, body.no_aplica)
    except store.ProductoNoEncontrado:
        store_db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El producto no es una notebook ni una PC") from None
    except store.ValorNoValido as exc:
        store_db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    store_db.commit()
    return _read(store_db, item_id, True)


@router.post("/{item_id}/soltar", response_model=ProductoSpecsResponse)
def soltar(
    body: SoltarRequest,
    item_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """Release a field a person fixed: the automatic load says its value from now on. 422 if it would be left empty."""
    if body.campo not in NOMBRES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Campo desconocido: {body.campo}")
    try:
        fijar.soltar(store_db, item_id, body.campo, user.id)
    except store.ProductoNoEncontrado:
        store_db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El producto no es una notebook ni una PC") from None
    except store.ValorNoValido as exc:
        store_db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    store_db.commit()
    return _read(store_db, item_id, True)


@router.post("/{item_id}/precargar", response_model=ProductoSpecsResponse)
def precargar(
    item_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """Re-pre-load one product from ML, its ERP name and its combo. Manual fields are kept as they are."""
    try:
        store.producto(store_db, item_id)
    except store.ProductoNoEncontrado:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El producto no es una notebook ni una PC") from None
    store.precargar(store_db, [item_id])
    store_db.commit()
    return _read(store_db, item_id, True)


NO_ES_SPECS = "El producto no es una notebook ni una PC"
YA_CAMBIO = "Los datos cambiaron mientras los mirabas. Revisá de nuevo qué va a cambiar."


@router.get("/{item_id}/herencia", response_model=HerenciaPreviaResponse)
def previa_herencia(
    item_id: int = Path(..., ge=1),
    seguir_ids: list[int] = Query(..., alias="seguir", min_length=1, max_length=200),
    _user: Usuario = Depends(require_permiso(PERMISO_VER)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """What these variants of the base `item_id` would change by following it, all together. Writes nothing."""
    try:
        previa = seguir.previa(store_db, item_id, seguir_ids)
    except store.ProductoNoEncontrado:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_ES_SPECS) from None
    except seguir.NoPuedeSeguir as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return HerenciaPreviaResponse(
        codigo=previa.codigo,
        variantes=[
            VariantePrevia(
                item_id=v.item_id,
                codigo=v.codigo,
                pedida=v.pedida,
                bloqueo=v.bloqueo,
                cambios=[
                    CambioPrevio(
                        campo=c.campo,
                        grupo=POR_NOMBRE[c.campo].grupo,
                        etiqueta=POR_NOMBRE[c.campo].etiqueta,
                        hoy=c.hoy,
                        nuevo=c.nuevo,
                        origen_hoy=c.origen_hoy,
                        origen=c.origen,
                    )
                    for c in v.cambios
                ],
            )
            for v in previa.variantes
        ],
    )


@router.post("/{item_id}/herencia", response_model=ProductoSpecsResponse)
def cambiar_herencia(
    body: HerenciaRequest,
    item_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """Make `seguir` follow the base `item_id` and `dejar` stop, all or none. `codigo`: the preview confirmed."""
    try:
        seguir.aplicar(store_db, item_id, seguir=body.seguir, dejar=body.dejar, codigo=body.codigo, usuario_id=user.id)
    except store.ProductoNoEncontrado:
        store_db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_ES_SPECS) from None
    except seguir.NoPuedeSeguir as exc:
        store_db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    except seguir.YaCambio:
        store_db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, YA_CAMBIO) from None
    store_db.commit()
    return _read(store_db, item_id, True)


@router.get("/{item_id}/herencia/historial", response_model=list[HerenciaEvento])
def historial_herencia(
    item_id: int = Path(..., ge=1),
    _user: Usuario = Depends(require_permiso(PERMISO_VER)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """Which variants of the base started or stopped following it, who did it and when; the last ones first."""
    return [
        HerenciaEvento(**{campo: getattr(e, campo) for campo in HerenciaEvento.model_fields})
        for e in seguir.historial(store_db, item_id)
    ]


@router.post("/{item_id}/herencia/historial/{evento_id}/deshacer", response_model=ProductoSpecsResponse)
def deshacer_herencia(
    item_id: int = Path(..., ge=1),
    evento_id: int = Path(..., ge=1),
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """Put the variants of one confirmation back as they were before it."""
    try:
        seguir.deshacer(store_db, item_id, evento_id, user.id)
    except store.ProductoNoEncontrado:
        store_db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_ES_SPECS) from None
    except LookupError:
        store_db.rollback()
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ese cambio no está en el historial de esta base") from None
    except seguir.YaCambio:
        store_db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "No se puede deshacer: alguna de esas variantes cambió después"
        ) from None
    store_db.commit()
    return _read(store_db, item_id, True)
