"""The mark of a test document: ARCA's homologation gives a real looking invoice, and BCentral's PDF does not say it."""

from __future__ import annotations

import io
import math

from pypdf import PdfReader, PdfWriter

MARCA = "PRUEBA - HOMOLOGACIÓN - SIN VALIDEZ FISCAL"
# Helvetica-Bold's average width of these letters, for one unit of size.
_ANCHO = 0.68


def marcar(contenido: bytes, titulo: str) -> bytes:
    """The same PDF with the mark on top of every page: across it, and in a line at its head. `titulo` is what the
    browser's tab says."""
    salida = PdfWriter(clone_from=PdfReader(io.BytesIO(contenido)))
    if not salida.pages:
        raise ValueError("the PDF has no pages")
    for pagina in salida.pages:
        caja = pagina.mediabox
        pagina.merge_page(_sello(float(caja.left), float(caja.bottom), float(caja.width), float(caja.height)))
    salida.add_metadata({"/Title": titulo})
    destino = io.BytesIO()
    salida.write(destino)
    return destino.getvalue()


def _sello(x: float, y: float, ancho: float, alto: float):  # noqa: ANN202 - pypdf's page
    """A page of that size with only the mark, written by hand: pypdf has no text drawing."""
    diagonal, angulo = math.hypot(ancho, alto), math.atan2(alto, ancho)
    coseno, seno = math.cos(angulo), math.sin(angulo)
    grande = diagonal * 0.8 / (len(MARCA) * _ANCHO)
    chica = min(12.0, ancho * 0.8 / (len(MARCA) * _ANCHO))
    # The baseline's middle on the middle of the page.
    largo = len(MARCA) * _ANCHO * grande
    inicio = x + (ancho - largo * coseno) / 2, y + (alto - largo * seno) / 2
    letras = MARCA.encode("cp1252")
    dibujo = b"".join(
        (
            b"q /E gs 0.8 0 0 rg BT ",
            f"/F {grande:.2f} Tf {coseno:.5f} {seno:.5f} {-seno:.5f} {coseno:.5f} ".encode(),
            f"{inicio[0]:.2f} {inicio[1]:.2f} Tm (".encode() + letras + b") Tj ET Q ",
            f"q 0.8 0 0 rg BT /F {chica:.2f} Tf 1 0 0 1 {x + ancho * 0.1:.2f} {y + alto - chica * 1.5:.2f} Tm (".encode(),
            letras + b") Tj ET Q",
        )
    )
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [{x} {y} {x + ancho} {y + alto}] /Contents 4 0 R".encode()
        + b" /Resources << /Font << /F 5 0 R >> /ExtGState << /E << /ca 0.35 >> >> >> >>",
        b"<< /Length " + str(len(dibujo)).encode() + b" >>\nstream\n" + dibujo + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    pdf, posiciones = b"%PDF-1.4\n", []
    for numero, objeto in enumerate(objetos, start=1):
        posiciones.append(len(pdf))
        pdf += f"{numero} 0 obj\n".encode() + objeto + b"\nendobj\n"
    tabla = b"".join(f"{p:010d} 00000 n \n".encode() for p in posiciones)
    pdf += (
        f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
        + tabla
        + f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{len(pdf)}\n%%EOF".encode()
    )
    return PdfReader(io.BytesIO(pdf)).pages[0]
