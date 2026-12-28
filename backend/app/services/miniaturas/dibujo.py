"""Draws one 1200x1200 notebook image (abm-variantes-e-imagenes, the design the owner approved): the base's photo, the
screen black or showing Windows, the processor's logo on the left and one blue strip per fact on the right.

Pure Pillow: no database, no files but the font.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps

LADO = 1200
PANTALLA_ARRIBA = 175  # every screen starts at the same height of the canvas
MARGEN = 55
LOGO_LADO = 200
ELEMENTOS_ARRIBA = 206
FRANJA_ANCHO, FRANJA_ALTO, FRANJA_SEPARACION = 400, 86, 28
FRANJA_COLOR = "#0040d8"
FUENTE_TAMANO, FUENTE_MINIMA = 47, 24
FUENTE = Path(__file__).resolve().parents[2] / "assets" / "inter" / "Inter.ttf"
REVISION = 1  # up when the drawing changes: the browsers ask for the images again
MAX_PIXELES = 40_000_000
FORMATOS = ("JPEG", "PNG", "WEBP")

Esquinas = Sequence[Sequence[float]]  # top left, top right, bottom right, bottom left


class ImagenInvalida(ValueError):
    """A file that is not a usable image; its Spanish message is for the person."""


@dataclass(frozen=True)
class Foto:
    imagen: Image.Image
    esquinas: Esquinas


def abrir(contenido: bytes) -> Image.Image:
    """The uploaded image, upright and fully decoded. `ImagenInvalida` when it is not one or is too large to open."""
    try:
        imagen = Image.open(io.BytesIO(contenido), formats=FORMATOS)
        if imagen.width * imagen.height > MAX_PIXELES:
            raise ImagenInvalida("La imagen es demasiado grande")
        imagen.load()
        return ImageOps.exif_transpose(imagen)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        if isinstance(exc, ImagenInvalida):
            raise
        raise ImagenInvalida("El archivo no es una imagen JPG, PNG o WebP") from None


def normalizar_foto(contenido: bytes) -> tuple[bytes, int, int]:
    """(JPEG, width, height) of an uploaded photo: as wide as the canvas, transparency on white."""
    imagen = _sobre_blanco(abrir(contenido))
    alto = round(imagen.height * LADO / imagen.width)
    if not 300 <= alto <= 2400:
        raise ImagenInvalida("La foto es demasiado angosta o demasiado baja")
    salida = io.BytesIO()
    imagen.resize((LADO, alto), Image.LANCZOS).save(salida, "JPEG", quality=95, subsampling=0)
    return salida.getvalue(), LADO, alto


def normalizar_logo(contenido: bytes) -> bytes:
    """PNG of an uploaded logo, with its transparency, no larger than needed."""
    imagen = abrir(contenido).convert("RGBA")
    if max(imagen.size) > 5 * min(imagen.size):
        raise ImagenInvalida("El logo es demasiado angosto o demasiado bajo")
    imagen.thumbnail((LOGO_LADO * 4, LOGO_LADO * 4), Image.LANCZOS)
    salida = io.BytesIO()
    imagen.save(salida, "PNG", optimize=True)
    return salida.getvalue()


def esquinas_validas(esquinas: Esquinas, ancho: int, alto: int) -> bool:
    """Four corners inside the photo, in order, that make a convex screen of a sensible size."""
    if len(esquinas) != 4 or not all(0 <= x <= ancho and 0 <= y <= alto for x, y in esquinas):
        return False
    giros = []
    for i in range(4):
        (ax, ay), (bx, by), (cx, cy) = (esquinas[(i + k) % 4] for k in range(3))
        giros.append((bx - ax) * (cy - by) - (by - ay) * (cx - bx))
    area = abs(sum(esquinas[i - 1][0] * esquinas[i][1] - esquinas[i][0] * esquinas[i - 1][1] for i in range(4))) / 2
    return all(g > 0 for g in giros) and area >= ancho * alto * 0.02


def proporcion(esquinas: Esquinas) -> float:
    """The marked screen's width over its height."""
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = esquinas
    ancho = (((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5 + ((cx - dx) ** 2 + (cy - dy) ** 2) ** 0.5) / 2
    alto = (((dx - ax) ** 2 + (dy - ay) ** 2) ** 0.5 + ((cx - bx) ** 2 + (cy - by) ** 2) ** 0.5) / 2
    return ancho / alto


def fondo(foto: Foto, logo: Image.Image, *, windows: Optional[Foto], negra: bool) -> Image.Image:
    """The canvas with the photo and the logo: all the images of a family with the same screen share it. `negra`: the
    screen goes black. `windows`: another photo whose screen is laid over this one's; None with `negra` false leaves
    the photo as it is, because it already shows Windows."""
    imagen = foto.imagen.convert("RGB")
    if negra:
        imagen.paste((0, 0, 0), (0, 0), _mascara(imagen.size, foto.esquinas))
    elif windows is not None:
        pantalla = windows.imagen.convert("RGB").transform(
            imagen.size, Image.PERSPECTIVE, _perspectiva(foto.esquinas, windows.esquinas), Image.BICUBIC
        )
        imagen.paste(pantalla, (0, 0), _mascara(imagen.size, foto.esquinas))
    lienzo = Image.new("RGB", (LADO, LADO), "white")
    lienzo.paste(imagen, (0, PANTALLA_ARRIBA - round(foto.esquinas[0][1])))

    escala = LOGO_LADO / max(logo.size)
    logo = logo.convert("RGBA").resize((round(logo.width * escala), round(logo.height * escala)), Image.LANCZOS)
    lienzo.paste(logo, (MARGEN, ELEMENTOS_ARRIBA), logo)
    return lienzo


def rotular(fondo_listo: Image.Image, franjas: Sequence[str]) -> Image.Image:
    """The finished image: a copy of the background with its blue strips."""
    lienzo = fondo_listo.copy()
    lapiz = ImageDraw.Draw(lienzo)
    izquierda = LADO - MARGEN - FRANJA_ANCHO
    for i, texto in enumerate(franjas):
        arriba = ELEMENTOS_ARRIBA + i * (FRANJA_ALTO + FRANJA_SEPARACION)
        lapiz.rectangle((izquierda, arriba, izquierda + FRANJA_ANCHO - 1, arriba + FRANJA_ALTO - 1), fill=FRANJA_COLOR)
        centro = (izquierda + FRANJA_ANCHO / 2, arriba + FRANJA_ALTO / 2)
        lapiz.text(centro, texto, font=_fuente_para(texto), fill="white", anchor="mm")
    return lienzo


def a_png(imagen: Image.Image) -> bytes:
    salida = io.BytesIO()
    imagen.save(salida, "PNG")
    return salida.getvalue()


def a_vista_previa(imagen: Image.Image, lado: int = 480) -> bytes:
    salida = io.BytesIO()
    imagen.resize((lado, lado), Image.LANCZOS).save(salida, "JPEG", quality=88)
    return salida.getvalue()


def _sobre_blanco(imagen: Image.Image) -> Image.Image:
    if imagen.mode in ("RGBA", "LA") or "transparency" in imagen.info:
        imagen = imagen.convert("RGBA")
        fondo = Image.new("RGB", imagen.size, "white")
        fondo.paste(imagen, (0, 0), imagen)
        return fondo
    return imagen.convert("RGB")


@lru_cache(maxsize=32)
def _fuente(tamano: int) -> ImageFont.FreeTypeFont:
    fuente = ImageFont.truetype(str(FUENTE), tamano)
    fuente.set_variation_by_axes([32, 500])  # optical size, weight
    return fuente


def _fuente_para(texto: str) -> ImageFont.FreeTypeFont:
    """The approved size; smaller only for a text that would not fit its strip."""
    tamano = FUENTE_TAMANO
    while tamano > FUENTE_MINIMA and _fuente(tamano).getlength(texto) > FRANJA_ANCHO - 20:
        tamano -= 1
    return _fuente(tamano)


def _mascara(tamano: tuple[int, int], esquinas: Esquinas) -> Image.Image:
    doble = Image.new("L", (tamano[0] * 2, tamano[1] * 2))
    ImageDraw.Draw(doble).polygon([(x * 2, y * 2) for x, y in esquinas], fill=255)
    return doble.resize(tamano, Image.LANCZOS)


def _perspectiva(destino: Esquinas, origen: Esquinas) -> list[float]:
    """Pillow's 8 coefficients that take each point of `destino` to its point in `origen` (Gauss-Jordan)."""
    m: list[list[float]] = []
    for (x, y), (u, v) in zip(destino, origen):
        m.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        m.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    for col in range(8):
        pivote = max(range(col, 8), key=lambda r: abs(m[r][col]))
        m[col], m[pivote] = m[pivote], m[col]
        m[col] = [v / m[col][col] for v in m[col]]
        for fila in range(8):
            if fila != col:
                k = m[fila][col]
                m[fila] = [v - k * c for v, c in zip(m[fila], m[col])]
    return [fila[8] for fila in m]
