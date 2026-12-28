"""The "Imágenes" tab of the ABM (abm-variantes-e-imagenes): the photo of a base notebook, its marked screen, the
processor logos, and the image of the base and of each variant, drawn on request and downloaded as a zip.

Looking and downloading need `productos.ver`; uploading and marking need `productos.editar_specs`. The endpoints that
draw give the database connections back first: drawing takes about a quarter of a second per image.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import UTC, datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.config import settings
from app.core.database import get_async_db, get_db, release_connection
from app.core.logging import get_logger
from app.models.miniatura import MiniaturaFoto, MiniaturaLogo
from app.models.usuario import Usuario
from app.routers.producto_specs import PERMISO_EDITAR, PERMISO_VER, get_producto_specs_db
from app.services.miniaturas import dibujo, store
from app.services.permisos_service import PermisosService
from app.services.producto_specs.campos import clave
from app.services.producto_specs.store import ProductoNoEncontrado

logger = get_logger("routers.producto_imagenes")
router = APIRouter(prefix="/producto-imagenes", tags=["Imágenes de productos"])


def _cache(pedida: Optional[str], actual: Optional[str]) -> dict[str, str]:
    """The browser keeps what it asked for by its version. Anything else is what there is now, and is not kept."""
    vale = pedida is not None and pedida == actual
    return {"Cache-Control": "private, max-age=604800, immutable" if vale else "no-store"}


class FotoInfo(BaseModel):
    ancho: int
    alto: int
    esquinas: Optional[list[tuple[float, float]]]  # None: the screen is not marked yet
    pantalla: Literal["negra", "windows"]
    version: str


class ImagenInfo(BaseModel):
    item_id: int
    codigo: Optional[str]
    sufijo: Optional[str]
    ram_gb: Optional[int]
    disco_gb: Optional[int]
    so_nombre: Optional[str]
    so_edicion: Optional[str]
    problema: Optional[str]  # why it is not drawn
    cargar_en: Optional[int]  # the product whose specs a person has to complete
    version: Optional[str]  # None while it cannot be drawn


class ImagenesResponse(BaseModel):
    item_id: int
    codigo: Optional[str]
    foto: Optional[FotoInfo]
    linea: Optional[str]
    procesador: Optional[str]
    pantalla: Optional[str]
    logo: Optional[Literal["manual", "fabrica"]]  # where the processor line's logo comes from
    logo_fabrica: bool  # there is one to go back to
    falta: Optional[Literal["foto", "esquinas"]]
    listas: int
    imagenes: list[ImagenInfo]
    can_edit: bool


class PantallaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    esquinas: list[tuple[float, float]] = Field(min_length=4, max_length=4)
    pantalla: Literal["negra", "windows"]
    version: str = Field(max_length=80)  # the photo the person marked


def _familia(db: Session, item_id: int) -> store.Familia:
    try:
        return store.leer(db, item_id)
    except ProductoNoEncontrado:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "El producto no es una notebook") from None
    except store.NoEsBase as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


def _familia_de_linea(db: Session, item_id: int, linea: str) -> store.Familia:
    """The family, when its processor line is still the one the person saw."""
    familia = _familia(db, item_id)
    if not familia.linea or clave(familia.linea) != clave(linea):
        raise HTTPException(status.HTTP_409_CONFLICT, "El procesador de la base cambió: recargá la página")
    return familia


def _familia_suelta(db: Session, permisos_db: Session, item_id: int) -> store.Familia:
    """The family, with this request's connections given back: what follows is only drawing."""
    familia = _familia(db, item_id)
    db.expunge_all()
    db.close()
    release_connection(permisos_db)
    return familia


def _version(foto: MiniaturaFoto) -> str:
    return foto.archivo.partition(".")[0]


def _respuesta(familia: store.Familia, can_edit: bool) -> ImagenesResponse:
    foto = familia.foto
    listas = {i.item_id for i in familia.listas}
    fabrica = familia.linea is not None and store.logo_de_fabrica(familia.linea) is not None
    return ImagenesResponse(
        item_id=familia.base.item_id,
        codigo=familia.base.codigo,
        foto=FotoInfo(
            ancho=foto.ancho,
            alto=foto.alto,
            esquinas=foto.esquinas,
            pantalla=foto.pantalla,
            version=_version(foto),
        )
        if foto
        else None,
        linea=familia.linea,
        procesador=familia.procesador,
        pantalla=familia.pantalla,
        logo="manual" if familia.linea and clave(familia.linea) in familia.logos else "fabrica" if fabrica else None,
        logo_fabrica=fabrica,
        falta=familia.falta,
        listas=len(listas),
        imagenes=[
            ImagenInfo(
                item_id=i.item_id,
                codigo=i.codigo,
                sufijo=i.sufijo,
                ram_gb=i.ram_gb,
                disco_gb=i.disco_gb,
                so_nombre=i.so_nombre,
                so_edicion=i.so_edicion,
                problema=i.problema,
                cargar_en=i.cargar_en,
                version=familia.version(i) if i.item_id in listas else None,
            )
            for i in familia.imagenes
        ],
        can_edit=can_edit,
    )


def _subida(archivo: UploadFile) -> bytes:
    maximo = settings.MINIATURAS_MAX_FILE_SIZE_MB * 1024 * 1024
    contenido = archivo.file.read(maximo + 1)  # sync: the endpoint runs in the threadpool
    if len(contenido) > maximo:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"La imagen pesa más de {settings.MINIATURAS_MAX_FILE_SIZE_MB} MB"
        )
    return contenido


def _guardar(db: Session, tabla, clave_columna: str, valores: dict, archivo: str) -> None:
    """Insert or replace one row and its file. The old file goes away once the row is in; the new one, if the row could
    not be written. After a failed commit both stay: nobody knows which one the row points to."""
    columna = tabla.__table__.c[clave_columna]
    try:
        # The first upload has no row to lock: two at once would leave a file that nobody points to.
        llave = f"{tabla.__tablename__}:{valores[clave_columna]}"
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(llave, 0))))
        anterior = db.query(tabla.archivo).filter(columna == valores[clave_columna]).scalar()
        datos = {**valores, "archivo": archivo, "updated_at": datetime.now(UTC)}
        orden = pg_insert(tabla).values(**datos)
        db.execute(
            orden.on_conflict_do_update(
                index_elements=[clave_columna], set_={k: v for k, v in datos.items() if k != clave_columna}
            )
        )
    except Exception:
        db.rollback()
        store.borrar_archivo(archivo)
        raise
    db.commit()
    store.borrar_archivo(anterior)


@router.get("/{item_id}", response_model=ImagenesResponse)
def leer(
    item_id: int,
    user: Usuario = Depends(require_permiso(PERMISO_VER)),
    db: Session = Depends(get_db),
    store_db: Session = Depends(get_producto_specs_db),
):
    can_edit = PermisosService(db).tiene_permiso(user, PERMISO_EDITAR)
    return _respuesta(_familia(store_db, item_id), can_edit)


@router.get("/{item_id}/foto")
def leer_foto(
    item_id: int,
    v: Optional[str] = None,
    _user: Usuario = Depends(require_permiso(PERMISO_VER)),
    store_db: Session = Depends(get_producto_specs_db),
):
    foto = store.foto_de(store_db, item_id)
    if foto is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "La base no tiene foto")
    try:
        return Response(store.leer_archivo(foto.archivo), media_type="image/jpeg", headers=_cache(v, _version(foto)))
    except store.SinArchivo as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


@router.put("/{item_id}/foto", response_model=ImagenesResponse)
def subir_foto(
    item_id: int,
    archivo: UploadFile = File(..., description="JPG, PNG o WebP"),
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """A new photo of the base. Its screen has to be marked again: it is another picture."""
    _familia(store_db, item_id)
    release_connection(store_db)  # preparing the photo needs no database
    try:
        contenido, ancho, alto = dibujo.normalizar_foto(_subida(archivo))
    except dibujo.ImagenInvalida as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    valores = {
        "item_id": item_id,
        "ancho": ancho,
        "alto": alto,
        "esquinas": None,
        "pantalla": store.NEGRA,
        "updated_by": user.id,
    }
    _guardar(store_db, MiniaturaFoto, "item_id", valores, store.escribir_archivo(contenido, "jpg"))
    logger.info("miniaturas: foto de %s por usuario %s", item_id, user.id)
    return _respuesta(_familia(store_db, item_id), True)


@router.put("/{item_id}/pantalla", response_model=ImagenesResponse)
def marcar_pantalla(
    item_id: int,
    body: PantallaRequest,
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """Where the photo's screen is and what it shows."""
    foto = store_db.get(MiniaturaFoto, item_id, with_for_update=True)
    if foto is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Primero subí la foto de la base")
    if body.version != _version(foto):
        raise HTTPException(status.HTTP_409_CONFLICT, "Otra persona cambió la foto: recargá la página")
    if not dibujo.esquinas_validas(body.esquinas, foto.ancho, foto.alto):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Los 4 puntos tienen que marcar la pantalla, sin cruzarse"
        )
    foto.esquinas = [[round(x, 1), round(y, 1)] for x, y in body.esquinas]
    foto.pantalla = body.pantalla
    foto.updated_by = user.id
    foto.updated_at = datetime.now(UTC)
    store_db.commit()
    return _respuesta(_familia(store_db, item_id), True)


@router.put("/{item_id}/logo", response_model=ImagenesResponse)
def subir_logo(
    item_id: int,
    linea: str = Form(..., min_length=1, max_length=120),
    archivo: UploadFile = File(..., description="JPG, PNG o WebP"),
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """The logo of the base's processor line, for every notebook of that line. `linea` is the one the person saw."""
    familia = _familia_de_linea(store_db, item_id, linea)
    release_connection(store_db)  # preparing the logo needs no database
    try:
        contenido = dibujo.normalizar_logo(_subida(archivo))
    except dibujo.ImagenInvalida as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    valores = {"clave": clave(familia.linea), "linea": familia.linea, "updated_by": user.id}
    _guardar(store_db, MiniaturaLogo, "clave", valores, store.escribir_archivo(contenido, "png"))
    logger.info("miniaturas: logo de %s por usuario %s", familia.linea, user.id)
    return _respuesta(_familia(store_db, item_id), True)


@router.delete("/{item_id}/logo", response_model=ImagenesResponse)
def volver_al_logo_de_fabrica(
    item_id: int,
    linea: str,
    user: Usuario = Depends(require_permiso(PERMISO_EDITAR)),
    store_db: Session = Depends(get_producto_specs_db),
):
    """Drop the line's logo loaded by hand, for every notebook of that line. Only when there is one to go back to."""
    familia = _familia_de_linea(store_db, item_id, linea)
    if store.logo_de_fabrica(familia.linea) is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{familia.linea} no tiene logo de fábrica")
    borrar = delete(MiniaturaLogo).where(MiniaturaLogo.clave == clave(familia.linea)).returning(MiniaturaLogo.archivo)
    archivo = store_db.execute(borrar).scalar()
    store_db.commit()
    store.borrar_archivo(archivo)
    logger.info("miniaturas: logo de fábrica de %s por usuario %s", familia.linea, user.id)
    return _respuesta(_familia(store_db, item_id), True)


@router.get("/{item_id}/zip")
def descargar_zip(
    item_id: int,
    _user: Usuario = Depends(require_permiso(PERMISO_VER)),
    permisos_db: Session = Depends(get_async_db),
    store_db: Session = Depends(get_producto_specs_db),
):
    """Every image that can be drawn, each named after its code."""
    familia = _familia_suelta(store_db, permisos_db, item_id)
    if not familia.listas:
        raise HTTPException(status.HTTP_409_CONFLICT, "Todavía no hay imágenes para descargar")
    salida = io.BytesIO()
    dibujante = store.Dibujante(familia)
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_STORED) as archivo:
        for imagen in familia.listas:
            archivo.writestr(f"{_nombre(imagen.codigo, imagen.item_id)}.png", dibujo.a_png(_dibujar(dibujante, imagen)))
    nombre = _nombre(familia.base.codigo, item_id)
    return Response(
        salida.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{nombre}-imagenes.zip"'},
    )


@router.get("/{item_id}/{variante_id}")
def leer_imagen(
    item_id: int,
    variante_id: int,
    v: Optional[str] = None,
    _user: Usuario = Depends(require_permiso(PERMISO_VER)),
    permisos_db: Session = Depends(get_async_db),
    store_db: Session = Depends(get_producto_specs_db),
):
    """A small preview of one image."""
    familia = _familia_suelta(store_db, permisos_db, item_id)
    imagen = next((i for i in familia.listas if i.item_id == variante_id), None)
    if imagen is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Esa imagen todavía no se puede armar")
    dibujada = _dibujar(store.Dibujante(familia), imagen)
    return Response(
        dibujo.a_vista_previa(dibujada), media_type="image/jpeg", headers=_cache(v, familia.version(imagen))
    )


def _dibujar(dibujante: store.Dibujante, imagen: store.Miniatura):
    try:
        return dibujante.dibujar(imagen)
    except store.SinArchivo as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


def _nombre(codigo: Optional[str], item_id: int) -> str:
    return re.sub(r"[^\w.+-]", "_", codigo or str(item_id), flags=re.ASCII)
