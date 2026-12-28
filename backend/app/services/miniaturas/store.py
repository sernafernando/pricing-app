"""The images of a base notebook and its variants: what each one says, what is missing, the photo and logo files.

Each image is drawn from the specs by the owner's rule (`producto_specs.herencia`): what a variant's code names, and
the base for the rest. That holds too for a variant that does not follow its base yet, whose stored specs may be wrong.
A missing fact is never guessed: that image is not drawn and says what it needs.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.logging import get_logger
from app.models.miniatura import MiniaturaFoto, MiniaturaLogo
from app.services.miniaturas import dibujo
from app.services.miniaturas.procesadores import FABRICA, archivo_de_fabrica, contradiccion
from app.services.producto_specs import normalize
from app.services.producto_specs import store as specs_store
from app.services.producto_specs.campos import FREEDOS, NOMBRES, NOTEBOOK, ORIGEN_NO_APLICA, clave
from app.services.producto_specs.herencia import heredar

logger = get_logger("services.miniaturas")

NEGRA, WINDOWS = "negra", "windows"
FALTA_ARCHIVO = "No está el archivo en el servidor. Subilo de nuevo"
NOMBRE_CORTO = {"ram_gb": "RAM", "disco_gb": "disco", "so_nombre": "sistema", "so_edicion": "edición de Windows"}
SIN_SISTEMA = (FREEDOS, "Sin sistema operativo")
PROPORCION_TOLERANCIA = 0.05  # another photo's screen is only laid over one of the same shape

RESOLUCIONES = {
    "1366x768": "HD",
    "1920x1080": "FHD",
    "1920x1200": "WUXGA",
    "2560x1440": "QHD",
    "2560x1600": "WQXGA",
    "3840x2160": "4K",
}

# Two at a time in each process: drawing is CPU, and a tab asks for every image of a family at once.
_dibujando = threading.BoundedSemaphore(2)


class NoEsBase(ValueError):
    """The images are made in the base: this product is a variant, or not a notebook."""


class SinArchivo(LookupError):
    """There is no photo, or its file is not on disk."""


@dataclass(frozen=True)
class Miniatura:
    """One product's image. `problema`: why it cannot be drawn; `cargar_en`: whose specs a person has to complete."""

    item_id: int
    codigo: Optional[str]
    sufijo: Optional[str]
    ram_gb: Optional[int]
    disco_gb: Optional[int]
    so_nombre: Optional[str]
    so_edicion: Optional[str]
    linea: Optional[str]
    franjas: tuple[str, ...]
    windows: bool
    problema: Optional[str]
    cargar_en: Optional[int]


@dataclass(frozen=True)
class Familia:
    base: specs_store.Producto
    foto: Optional[MiniaturaFoto]
    donante: Optional[MiniaturaFoto]  # the photo whose Windows screen is used
    logos: Mapping[str, str]  # the file of each line loaded by hand, by the line's key
    linea: Optional[str]  # None too when the processor's data contradict each other
    procesador: Optional[str]  # brand and line, as the person reads it
    pantalla: Optional[str]
    falta: Optional[str]  # "foto" / "esquinas": nothing can be drawn yet
    imagenes: list[Miniatura]

    @property
    def listas(self) -> list[Miniatura]:
        return [] if self.falta else [i for i in self.imagenes if i.problema is None]

    def version(self, imagen: Miniatura) -> str:
        """Changes when the drawn image would."""
        logo = logo_de(self.logos, imagen.linea) if imagen.linea else None
        fotos = [[f.archivo, f.esquinas, f.pantalla] if f else None for f in (self.foto, self.donante)]
        datos = [dibujo.REVISION, fotos, logo and _huella(logo), imagen.franjas, imagen.windows]
        return hashlib.sha256(json.dumps(datos).encode()).hexdigest()[:12]


# --- reading ---------------------------------------------------------------------------------------------------


def leer(db: Session, item_id: int) -> Familia:
    """The family of a base notebook. `NoEsBase` for a variant or a PC; `ProductoNoEncontrado` for anything else."""
    prod, row = specs_store.leer(db, item_id)
    if prod.tipo != NOTEBOOK:
        raise NoEsBase("Las imágenes son solo para notebooks")
    base, variantes = specs_store.leer_familia(db, item_id)
    if base is not None:
        raise NoEsBase(f"Las imágenes se arman en la base, {base[0].codigo}")
    foto = foto_de(db, item_id)
    donante = _donante(db, foto)
    logos = {logo.clave: logo.archivo for logo in db.query(MiniaturaLogo) if _en_disco(logo.archivo)}

    if not _existe(FABRICA, carpeta=True):
        logger.error("miniaturas: falta copiar los logos de fábrica al servidor, en %s", _raiz() / FABRICA)

    propios = _valores(row)
    finales = {item_id: propios}
    imagenes = [_miniatura(prod, None, *propios, foto, donante, logos, item_id)]
    pendientes = list(variantes)
    while pendientes:  # a variant may hang from another one: its own base goes first
        listas = [v for v in pendientes if v.vinculo.base in finales]
        if not listas:
            logger.error(
                "miniaturas: variantes de %s sin su base: %s", item_id, [v.producto.item_id for v in pendientes]
            )
            break
        for v in listas:
            finales[v.producto.item_id] = heredar(
                v.vinculo,
                finales[v.vinculo.base],
                _valores(v.row),
                freedos=normalize.titulo_freedos(v.producto.descripcion),
            )
        pendientes = [v for v in pendientes if v.producto.item_id not in finales]
    for v in variantes:
        if v.producto.item_id in finales:
            imagenes.append(_miniatura(v.producto, v, *finales[v.producto.item_id], foto, donante, logos, item_id))
    falta = "foto" if foto is None else "esquinas" if foto.esquinas is None else None
    de_base = propios[0]
    linea = de_base["cpu_linea"]
    if contradiccion(de_base["cpu_marca"], linea, de_base["cpu_modelo"]):
        linea = None
    procesador = " ".join(v for v in (de_base["cpu_marca"], de_base["cpu_linea"]) if v) or None
    return Familia(prod, foto, donante, logos, linea, procesador, texto_pantalla(de_base), falta, imagenes)


def foto_de(db: Session, item_id: int) -> Optional[MiniaturaFoto]:
    """The base's photo; None as well when its file is lost, so it is asked for again."""
    foto = db.get(MiniaturaFoto, item_id)
    return foto if foto is not None and _en_disco(foto.archivo) else None


def logo_de(logos: Mapping[str, str], linea: str) -> Optional[str]:
    """The line's logo: the one loaded by hand, else the factory one. None when there is neither."""
    return logos.get(clave(linea)) or logo_de_fabrica(linea)


def leer_logo(logos: Mapping[str, str], linea: str) -> bytes:
    archivo = logo_de(logos, linea)
    if archivo is None:
        raise SinArchivo(f"Falta el logo de {linea}")
    return leer_archivo(archivo)


def logo_de_fabrica(linea: str) -> Optional[str]:
    archivo = archivo_de_fabrica(linea)
    return archivo if _existe(archivo) else None


def _valores(row: Optional[Mapping[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    row = row or {}
    return {n: row.get(n) for n in NOMBRES}, dict(row.get("origenes") or {})


def texto_pantalla(valores: Mapping[str, Any]) -> Optional[str]:
    """`15,6" FHD`; None while the size or the resolution is missing."""
    pulgadas, resolucion = valores["pantalla_pulgadas"], valores["pantalla_resolucion"]
    if pulgadas is None or resolucion is None:
        return None
    return f'{f"{float(pulgadas):g}".replace(".", ",")}" {RESOLUCIONES.get(resolucion, resolucion)}'


def _capacidad(gb: int) -> str:
    return f"{gb // 1024} TB" if gb >= 1024 and gb % 1024 == 0 else f"{gb} GB"


def _lista(cosas: list[str]) -> str:
    return cosas[0] if len(cosas) == 1 else f"{', '.join(cosas[:-1])} y {cosas[-1]}"


def _miniatura(prod, variante, valores, origenes, foto, donante, logos, base_id) -> Miniatura:
    pantalla, linea, sistema = texto_pantalla(valores), valores["cpu_linea"], valores["so_nombre"]
    windows = sistema == "Windows"
    # What a person loads in the product itself, and what they load in the base.
    propias = [c for c in ("ram_gb", "disco_gb", "so_nombre") if valores[c] is None]
    if windows and valores["so_edicion"] is None and origenes.get("so_edicion") != ORIGEN_NO_APLICA:
        propias.append("so_edicion")
    comunes = [n for v, n in ((linea, "procesador"), (pantalla, "tamaño y resolución de pantalla")) if v is None]
    if valores["disco_tipo"] is None and origenes.get("disco_tipo") != ORIGEN_NO_APLICA:
        comunes.append("tipo de disco")
    faltan = [NOMBRE_CORTO[c] for c in propias] + comunes
    problema, cargar_en = None, None
    if faltan:
        problema = f"{'Falta' if len(faltan) == 1 else 'Faltan'} {_lista(faltan)}"
        if variante is not None and variante.contradice and "so_nombre" in propias:
            problema = f"El código dice Windows y el título, FreeDOS. {problema}"
        elif variante is not None and variante.vinculo.sufijo and variante.vinculo.dice is None:
            problema = f"No se entiende «{variante.vinculo.sufijo}». {problema}"
        en_la_variante = variante is not None and set(propias) & set(
            variante.vinculo.editables(normalize.titulo_freedos(prod.descripcion))
        )
        cargar_en = prod.item_id if en_la_variante else base_id
    elif contradice := contradiccion(valores["cpu_marca"], linea, valores["cpu_modelo"]):
        problema, cargar_en = f"El procesador no cuadra: {contradice}", base_id
    elif not windows and sistema not in SIN_SISTEMA:
        problema = f"No hay imagen para {sistema}"
    elif logo_de(logos, linea) is None:
        problema = f"Falta el logo de {linea}"
    elif windows and foto is not None and foto.esquinas and foto.pantalla != WINDOWS and donante is None:
        problema = "Falta una foto con Windows de una pantalla de la misma forma"
    franjas: tuple[str, ...] = ()
    if not faltan:
        disco = " ".join(p for p in (_capacidad(valores["disco_gb"]), valores["disco_tipo"]) if p)
        version = normalize.windows_version(prod.descripcion)
        edicion = " ".join(p for p in ("Windows", version, valores["so_edicion"]) if p)
        franjas = (f"{valores['ram_gb']} GB RAM", disco, pantalla, *([edicion] if windows else []))
    return Miniatura(
        item_id=prod.item_id,
        codigo=prod.codigo,
        sufijo=variante.vinculo.sufijo if variante is not None else None,
        ram_gb=valores["ram_gb"],
        disco_gb=valores["disco_gb"],
        so_nombre=sistema,
        so_edicion=valores["so_edicion"],
        linea=linea,
        franjas=franjas,
        windows=windows,
        problema=problema,
        cargar_en=cargar_en,
    )


def _donante(db: Session, foto: Optional[MiniaturaFoto]) -> Optional[MiniaturaFoto]:
    """The marked photo with Windows whose screen has the shape closest to this one's."""
    if foto is None or not foto.esquinas or foto.pantalla == WINDOWS:
        return None
    propia = dibujo.proporcion(foto.esquinas)
    candidatas = [
        (abs(dibujo.proporcion(f.esquinas) / propia - 1), f.item_id, f)
        for f in db.query(MiniaturaFoto).filter(MiniaturaFoto.pantalla == WINDOWS)
        if f.esquinas and _en_disco(f.archivo)
    ]
    mejor = min(candidatas, key=lambda c: c[:2], default=None)
    return mejor[2] if mejor and mejor[0] <= PROPORCION_TOLERANCIA else None


# --- drawing ---------------------------------------------------------------------------------------------------


class Dibujante:
    """Draws a family's images, reading each file and laying each screen once. Uses no database."""

    def __init__(self, familia: Familia) -> None:
        self._familia = familia
        self._fondos: dict[tuple[bool, Optional[str]], Any] = {}

    def dibujar(self, imagen: Miniatura):
        """The image, drawn now. `SinArchivo` when a file is missing."""
        with _dibujando:
            cual = (imagen.windows, imagen.linea)
            if cual not in self._fondos:
                self._fondos[cual] = self._fondo(*cual)
            return dibujo.rotular(self._fondos[cual], imagen.franjas)

    def _fondo(self, windows: bool, linea: str):
        familia = self._familia
        logo = _abrir(leer_logo(familia.logos, linea), f"logo de {linea}")
        donante = _foto(familia.donante) if windows and familia.donante is not None else None
        return dibujo.fondo(_foto(familia.foto), logo, windows=donante, negra=not windows)


def _abrir(contenido: bytes, cual: str):
    """The image of a file of ours. One that got damaged on disk is as good as missing."""
    try:
        return dibujo.abrir(contenido)
    except dibujo.ImagenInvalida:
        logger.error("miniaturas: archivo dañado, %s", cual)
        raise SinArchivo(FALTA_ARCHIVO) from None


def _foto(foto: MiniaturaFoto) -> dibujo.Foto:
    return dibujo.Foto(_abrir(leer_archivo(foto.archivo), foto.archivo), foto.esquinas)


# --- files -----------------------------------------------------------------------------------------------------


def _raiz() -> Path:
    return Path(settings.MINIATURAS_UPLOADS_DIR).resolve()


def _ruta(nombre: str) -> Path:
    raiz = _raiz()
    ruta = (raiz / nombre).resolve()
    if not ruta.is_relative_to(raiz):
        raise SinArchivo("La ruta del archivo no es válida")
    return ruta


def _existe(nombre: str, *, carpeta: bool = False) -> bool:
    """A link to outside the uploads folder counts as not there."""
    try:
        ruta = _ruta(nombre)
        return ruta.is_dir() if carpeta else ruta.is_file()
    except (SinArchivo, OSError):
        return False


def _huella(nombre: str) -> list:
    """The file and its date: a factory logo keeps its name when another one replaces it."""
    try:
        return [nombre, _ruta(nombre).stat().st_mtime_ns]
    except (SinArchivo, OSError):
        return [nombre, None]


def _en_disco(nombre: str) -> bool:
    if _existe(nombre):
        return True
    logger.error("miniaturas: no está el archivo %s", nombre)
    return False


def leer_archivo(nombre: str) -> bytes:
    try:
        return _ruta(nombre).read_bytes()
    except OSError:
        logger.error("miniaturas: no está el archivo %s", nombre)
        raise SinArchivo(FALTA_ARCHIVO) from None


def escribir_archivo(contenido: bytes, extension: str) -> str:
    raiz = _raiz()
    raiz.mkdir(parents=True, exist_ok=True)
    nombre = f"{uuid.uuid4().hex}.{extension}"
    try:
        with open(raiz / nombre, "xb") as destino:
            destino.write(contenido)
    except Exception:
        borrar_archivo(nombre)
        raise
    return nombre


def borrar_archivo(nombre: Optional[str]) -> None:
    if not nombre:
        return
    try:
        _ruta(nombre).unlink(missing_ok=True)
    except (SinArchivo, OSError):
        logger.warning("miniaturas: no se pudo borrar %s", nombre)
