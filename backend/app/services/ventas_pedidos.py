"""The changes of a pedido, its documents and its stock (`app.models.venta_pedido` explains the states).

Every change goes through here, with the PEDIDO's row locked, whatever part of it changes: that is what makes the rules
between its documents hold with two workers or two people at once. Nothing here calls Odoo or GBP, and the caller
commits: before the external call, and again with its answer.

- An invoice never has more than what is left to invoice, nor a credit note more than what its invoice has left.
- What was credited is invoiced again in the same pedido, once ARCA approved the credit note: other invoice data is not
  another sale. A venta por fuera is opened again for that, or annulled.
- Por fuera, the stock goes after the invoice: whole, given by ARCA's production, and not credited.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Mapping, Optional

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.orm import Session, aliased, selectinload

from app.core.config import settings
from app.models.odoo_cliente import OdooCliente
from app.models.venta_pedido import (
    ANULADO,
    BORRADOR,
    CERRADO,
    COMPROBANTE,
    CONFIRMADO,
    CREADO,
    EMITIDO,
    ENVIANDO,
    EVENTO_ANULADA,
    FACTURA,
    FUERA,
    INCIERTO,
    NO_APLICA,
    NOTA_CREDITO,
    NOTA_DEBITO,
    PENDIENTE,
    PESOS,
    PRODUCCION,
    RECHAZADO,
    TRANSICIONES_DOCUMENTO,
    TRANSICIONES_STOCK,
    VIVOS,
    VentaDocumento,
    VentaDocumentoLinea,
    VentaPedido,
    VentaPedidoLinea,
)
from app.services import document_history
from app.services.document_history import SALES_ORDER, Change

_LARGO_ERROR = 500
_CLASES = {FACTURA: "factura", NOTA_CREDITO: "nota de crédito", NOTA_DEBITO: "nota de débito"}
# With no news of what was being sent by then, the process died: a worker asks Odoo again with the same `clave`, or
# takes the stock to `incierto`.
_SIN_NOTICIAS = timedelta(minutes=5)
# After this many attempts without an answer, a person is told.
INTENTOS_AVISO = 5
# One refused or closed is looked for in Odoo from here on (`ventas_documentos_envio.espera_control`).
PRIMER_CONTROL = timedelta(minutes=10)
_CONTROLADOS = (RECHAZADO, CERRADO)
_DE_ANTES = {RECHAZADO: ". En Pricing estaba rechazada", CERRADO: ". En Pricing estaba cerrada"}
_SIN_STOCK = (NO_APLICA, PENDIENTE)
# What each stock step brings with it.
_DATOS_STOCK = {ENVIANDO: {"gbp_documento"}, CREADO: {"gbp_bra_id", "gbp_soh_id"}}
# `pendiente` has not called GBP and `incierto` only looks: trying again is safe.
_STOCK_REINTENTABLE = (PENDIENTE, INCIERTO)


class PedidoNoEncontrado(LookupError):
    """There is no pedido, or no document, with that id."""


class CambioInvalido(RuntimeError):
    """It is not in a state that allows it: somebody else moved it, or it was already sent."""


@dataclass(frozen=True)
class Receptor:
    """The customer's fiscal data at the moment of invoicing, and the rate: pesos per unit of the pedido's currency.
    Only a pedido in pesos may leave it out."""

    documento_tipo: str
    documento: str
    condicion_iva: str
    cotizacion: Optional[Decimal] = None


# --- The pedido --------------------------------------------------------------------------------------------------


def tomar(db: Session, pedido_id: int) -> VentaPedido:
    """The pedido with its row locked until the caller commits, and its data as it is now."""
    db.flush()  # the application's sessions do not: reading the row again would lose what the caller edited
    pedido = db.scalars(
        select(VentaPedido)
        .where(VentaPedido.id == pedido_id)
        .options(selectinload(VentaPedido.lineas))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if pedido is None:
        raise PedidoNoEncontrado(pedido_id)
    return pedido


def confirmar(db: Session, pedido_id: int, usuario_id: Optional[int] = None) -> VentaPedido:
    """Its content stops changing: from now on it can be invoiced and its stock discounted."""
    pedido = tomar(db, pedido_id)
    _exigir(pedido.estado == BORRADOR, f"pedido {pedido_id} is {pedido.estado}, not {BORRADOR}")
    _exigir(bool(pedido.lineas), f"pedido {pedido_id} has no lines")
    if pedido.canal == FUERA:
        _exigir(None not in (pedido.pricing_cust_id, pedido.sm_id), f"pedido {pedido_id} needs customer and seller")
    pedido.estado = CONFIRMADO
    _anotar(db, pedido.id, "Confirmó la venta", usuario_id)
    db.flush()
    return pedido


def abrir_para_editar(db: Session, pedido_id: int, usuario_id: Optional[int] = None) -> VentaPedido:
    """The locked pedido in `borrador`, for the caller to change its content."""
    pedido = tomar(db, pedido_id)
    _exigir_sin_efectos(db, pedido)
    if pedido.estado != BORRADOR:
        _anotar(db, pedido.id, "Volvió la venta a borrador para corregirla", usuario_id)
    pedido.estado = BORRADOR
    if pedido.stock_estado == NO_APLICA:
        # That no GBP document goes with it was said of the goods it had before.
        pedido.stock_estado = PENDIENTE
        pedido.stock_ultimo_error = None
    return pedido


def anular(db: Session, pedido_id: int, usuario_id: Optional[int] = None, motivo: Optional[str] = None) -> VentaPedido:
    """Abandon it. One that is invoiced is credited first."""
    pedido = tomar(db, pedido_id)
    _exigir_sin_efectos(db, pedido)
    pedido.estado = ANULADO
    _anotar(db, pedido.id, f"{EVENTO_ANULADA}: {motivo}" if motivo else EVENTO_ANULADA, usuario_id)
    pedido.stock_proximo_intento_el = None
    db.flush()
    return pedido


def asignar_cliente(db: Session, pedido_id: int, pricing_cust_id: int, usuario_id: Optional[int] = None) -> VentaPedido:
    """Who it will be invoiced to. An ML or Tienda Nube order may learn it after its stock went down, or change it
    once all that was invoiced is credited. A venta por fuera changes it only as a borrador."""
    pedido = tomar(db, pedido_id)
    if pedido.canal == FUERA:
        _exigir(pedido.estado == BORRADOR, f"pedido {pedido_id} is {pedido.estado}, not {BORRADOR}")
    _exigir_sin_documentos(db, pedido)
    if pedido.pricing_cust_id != pricing_cust_id:
        cambio = Change(
            label="Cliente",
            before=_nombre_cliente(db, pedido.pricing_cust_id),
            after=_nombre_cliente(db, pricing_cust_id),
        )
        _anotar(db, pedido.id, "Cambió el cliente", usuario_id, [cambio])
    pedido.pricing_cust_id = pricing_cust_id
    db.flush()
    return pedido


def _nombre_cliente(db: Session, cust_id: Optional[int]) -> Optional[str]:
    if cust_id is None:
        return None
    nombre = db.scalar(select(OdooCliente.nombre).where(OdooCliente.pricing_cust_id == cust_id))
    return f"{nombre or 'Sin nombre'} (N° {cust_id})"


def _anotar(
    db: Session, pedido_id: int, texto: str, usuario_id: Optional[int] = None, cambios: Optional[list[Change]] = None
) -> None:
    """A line in the history of its chat. Without a user, Pricing did it."""
    document_history.record(db, SALES_ORDER, pedido_id, texto, user_id=usuario_id, changes=cambios)


def _exigir(condicion: bool, mensaje: str) -> None:
    if not condicion:
        raise CambioInvalido(mensaje)


def _exigir_sin_efectos(db: Session, pedido: VentaPedido) -> None:
    _exigir_sin_documentos(db, pedido)
    _exigir(pedido.stock_estado in _SIN_STOCK, f"the stock of pedido {pedido.id} is {pedido.stock_estado}")


def _exigir_sin_documentos(db: Session, pedido: VentaPedido) -> None:
    _exigir(pedido.estado != ANULADO, f"pedido {pedido.id} is {ANULADO}")
    vigentes = en_vigor(db, pedido.id)
    _exigir(not vigentes, f"pedido {pedido.id} has document {min(vigentes, default=None)}, issued or maybe issued")


# --- Its documents -----------------------------------------------------------------------------------------------


def por_facturar(db: Session, pedido_id: int) -> dict[int, Decimal]:
    """What is left to invoice of each line, by its id; the ones with nothing left are not there."""
    del_pedido = VentaDocumento.pedido_id == pedido_id
    facturado = _cantidades(db, del_pedido, FACTURA)
    # Not those whose answer is missing: ARCA may never have approved them.
    acreditado = _cantidades(db, del_pedido, NOTA_CREDITO, (EMITIDO,))
    lineas = db.execute(
        select(VentaPedidoLinea.id, VentaPedidoLinea.cantidad)
        .where(VentaPedidoLinea.pedido_id == pedido_id)
        .order_by(VentaPedidoLinea.renglon)
    )
    restos = (
        (linea_id, cantidad - facturado.get(linea_id, 0) + acreditado.get(linea_id, 0)) for linea_id, cantidad in lineas
    )
    return {linea_id: resto for linea_id, resto in restos if resto > 0}


def por_acreditar(db: Session, factura_id: int) -> dict[int, Decimal]:
    """What is left to credit of an invoice, by the pedido's line id."""
    acreditado = _cantidades(db, VentaDocumento.origen_id == factura_id, NOTA_CREDITO)
    lineas = db.execute(
        select(VentaDocumentoLinea.pedido_linea_id, VentaDocumentoLinea.cantidad)
        .where(VentaDocumentoLinea.documento_id == factura_id)
        .order_by(VentaDocumentoLinea.renglon)
    )
    restos = ((linea_id, cantidad - acreditado.get(linea_id, 0)) for linea_id, cantidad in lineas)
    return {linea_id: resto for linea_id, resto in restos if resto > 0}


def acreditadas(db: Session, pedido_id: int) -> set[int]:
    """Its invoices that ARCA's credit notes left at nothing."""
    # By the whole quantity: once the pedido is corrected, the lines of an old document have no line of it.
    documentos = db.execute(
        select(
            VentaDocumento.id, VentaDocumento.clase, VentaDocumento.origen_id, func.sum(VentaDocumentoLinea.cantidad)
        )
        .join(VentaDocumentoLinea, VentaDocumentoLinea.documento_id == VentaDocumento.id)
        .where(VentaDocumento.pedido_id == pedido_id, VentaDocumento.estado == EMITIDO)
        .group_by(VentaDocumento.id)
    ).all()
    facturado = {id_: cantidad for id_, clase, _, cantidad in documentos if clase == FACTURA}
    acreditado: dict[int, Decimal] = {}
    for _, clase, origen_id, cantidad in documentos:
        if clase == NOTA_CREDITO:
            acreditado[origen_id] = acreditado.get(origen_id, Decimal(0)) + cantidad
    return {id_ for id_, cantidad in facturado.items() if acreditado.get(id_, 0) >= cantidad}


def is_credited(invoice: Any) -> ColumnElement[bool]:
    """SQL: whether that issued invoice (an alias of `VentaDocumento`) is one of `acreditadas`."""
    note, of_invoice, of_note = aliased(VentaDocumento), aliased(VentaDocumentoLinea), aliased(VentaDocumentoLinea)
    invoiced = select(func.sum(of_invoice.cantidad)).where(of_invoice.documento_id == invoice.id)
    credited = (
        select(func.coalesce(func.sum(of_note.cantidad), 0))
        .join(note, of_note.documento_id == note.id)
        .where(note.origen_id == invoice.id, note.clase == NOTA_CREDITO, note.estado == EMITIDO)
    )
    return credited.correlate(invoice).scalar_subquery() >= invoiced.correlate(invoice).scalar_subquery()


def en_vigor(db: Session, pedido_id: int) -> set[int]:
    """Its documents issued or being sent, without the invoices wholly credited and their notes."""
    fuera = acreditadas(db, pedido_id)
    vivos = db.execute(
        select(VentaDocumento.id, VentaDocumento.origen_id).where(
            VentaDocumento.pedido_id == pedido_id, VentaDocumento.estado.in_(VIVOS)
        )
    )
    return {id_ for id_, origen_id in vivos if id_ not in fuera and origen_id not in fuera}


def _cantidades(db: Session, de: Any, clase: str, estados: tuple[str, ...] = VIVOS) -> dict[int, Decimal]:
    """Per line, what the documents of that kind hold; the ones that may have been issued count too."""
    consulta = (
        select(VentaDocumentoLinea.pedido_linea_id, func.sum(VentaDocumentoLinea.cantidad))
        .join(VentaDocumento, VentaDocumento.id == VentaDocumentoLinea.documento_id)
        .where(de, VentaDocumento.clase == clase, VentaDocumento.estado.in_(estados))
        .group_by(VentaDocumentoLinea.pedido_linea_id)
    )
    return dict(db.execute(consulta).tuples().all())


def nueva_factura(
    db: Session,
    pedido_id: int,
    receptor: Receptor,
    cantidades: Optional[Mapping[int, Decimal]] = None,
    usuario_id: Optional[int] = None,
) -> VentaDocumento:
    """An invoice ready to be sent, of `cantidades` (by the pedido's line id) or of all that is left."""
    pedido = tomar(db, pedido_id)
    documento = VentaDocumento(pedido_id=pedido.id, clase=FACTURA, creado_por_usuario_id=usuario_id)
    _llenar_factura(db, pedido, documento, receptor, cantidades)
    return documento


def nueva_nota_credito(
    db: Session,
    factura_id: int,
    cantidades: Optional[Mapping[int, Decimal]] = None,
    usuario_id: Optional[int] = None,
) -> VentaDocumento:
    """A credit note ready to be sent, with the invoice's own receiver, currency, rate and prices."""
    pedido, factura = _tomar_documento(db, factura_id)
    nota = VentaDocumento(
        pedido_id=pedido.id, clase=NOTA_CREDITO, origen_id=factura.id, creado_por_usuario_id=usuario_id
    )
    _llenar_nota(db, factura, nota, cantidades)
    return nota


def reenviar(
    db: Session,
    documento_id: int,
    receptor: Optional[Receptor] = None,
    cantidades: Optional[Mapping[int, Decimal]] = None,
) -> VentaDocumento:
    """A refused document, ready to be sent again with the same `clave` and the content of now. An invoice brings its
    receiver and rate again; a note takes its invoice's."""
    pedido, documento = _tomar_documento(db, documento_id)
    _exigir(documento.estado == RECHAZADO, f"document {documento_id} is {documento.estado}, not {RECHAZADO}")
    if documento.clase == FACTURA:
        if receptor is None:
            raise ValueError("an invoice brings its receiver and its rate every time it is sent")
        _llenar_factura(db, pedido, documento, receptor, cantidades)
    elif documento.clase == NOTA_CREDITO:
        if receptor is not None:
            raise ValueError("a credit note has its invoice's receiver")
        _llenar_nota(db, db.get_one(VentaDocumento, documento.origen_id), documento, cantidades)
    else:
        raise CambioInvalido(f"document {documento_id}: a {documento.clase} is not made here yet")
    return documento


def registrar_emision(db: Session, documento_id: int, qr: Optional[str] = None, **comprobante: Any) -> VentaDocumento:
    """ARCA approved it: `comprobante` is all of `COMPROBANTE`. Also one that was refused or closed here: whatever
    Pricing believed, it exists."""
    _, documento = _tomar_documento(db, documento_id)
    antes = documento.estado
    _emitir(documento, qr, comprobante)
    documento.proximo_intento_el = datetime.now(UTC)  # its PDF is what is left
    _anotar(db, documento.pedido_id, _emitido(documento) + _DE_ANTES.get(antes, ""))
    db.flush()
    return documento


def registrar_rechazo(db: Session, documento_id: int, error: str) -> VentaDocumento:
    """It was surely not issued, and `error` says why."""
    _, documento = _tomar_documento(db, documento_id)
    _mover_documento(documento, RECHAZADO)
    documento.ultimo_error = error[:_LARGO_ERROR]
    documento.proximo_intento_el = datetime.now(UTC) + PRIMER_CONTROL
    _anotar(db, documento.pedido_id, f"No se pudo emitir la {nombre(documento)}: {documento.ultimo_error}")
    db.flush()
    return documento


def resolver_a_mano(
    db: Session,
    documento_id: int,
    nota: str,
    usuario_id: int,
    qr: Optional[str] = None,
    **comprobante: Any,
) -> VentaDocumento:
    """A person found out what became of a document whose answer never came. With its data, it had been issued. Without
    it, it was never issued or was undone in ARCA's own page: it is closed, Pricing never sends its `clave` again, and
    what it had can be invoiced or credited with another document."""
    if not nota.strip():
        raise ValueError("say what was found and done")
    if qr and not comprobante:
        raise ValueError("a QR is of an issued document: its data is missing")
    _, documento = _tomar_documento(db, documento_id)
    if comprobante:
        _emitir(documento, qr, comprobante)
    else:
        _mover_documento(documento, CERRADO)
        documento.proximo_intento_el = datetime.now(UTC) + PRIMER_CONTROL
    documento.resuelto_nota = nota.strip()[:_LARGO_ERROR]
    documento.resuelto_por_usuario_id = usuario_id
    texto = _emitido(documento) if comprobante else f"Cerró la {_CLASES[documento.clase]} que no tuvo respuesta"
    _anotar(db, documento.pedido_id, f"{texto}. {documento.resuelto_nota}", usuario_id)
    db.flush()
    return documento


def preguntar_de_nuevo(db: Session, documento_id: int, usuario_id: int) -> None:
    """Ask Odoo now for one without an answer, instead of when it was due or never."""
    _, documento = _tomar_documento(db, documento_id)
    _exigir(documento.estado == ENVIANDO, f"document {documento_id} is {documento.estado}, not {ENVIANDO}")
    documento.proximo_intento_el = datetime.now(UTC)
    _anotar(db, documento.pedido_id, f"Pidió preguntar de nuevo por la {nombre(documento)}", usuario_id)
    db.flush()


def controlar_despues(db: Session, documento_id: int, cuando: Callable[[int], Optional[datetime]]) -> None:
    """Odoo does not have a refused or closed one as issued: count it, and when to look again. Its reason stays."""
    _, documento = _tomar_documento(db, documento_id)
    _exigir(documento.estado in _CONTROLADOS, f"document {documento_id} is {documento.estado}")
    documento.intentos += 1
    documento.proximo_intento_el = cuando(documento.intentos)
    db.flush()


def espera_respuesta(estado: str, intentos: int, proximo_intento_el: Optional[datetime]) -> tuple[bool, bool]:
    """Of a document being sent: whether an attempt was left without an answer, and whether a person has to look."""
    enviando = estado == ENVIANDO
    return enviando and intentos > 0, enviando and (intentos >= INTENTOS_AVISO or proximo_intento_el is None)


def nombre(documento: VentaDocumento) -> str:
    """What it is, for a person to read: a test always says so, also before ARCA answers."""
    prueba = "" if (documento.ambiente or settings.ODOO_ARCA_AMBIENTE) == PRODUCCION else " de prueba"
    return f"{_CLASES[documento.clase]}{prueba}"


def nombre_impreso(documento: VentaDocumento) -> str:
    """What its PDF is called, as a file and in the browser's tab."""
    clase = {FACTURA: "factura", NOTA_CREDITO: "nota-de-credito"}.get(documento.clase, documento.clase)
    prueba = "" if documento.ambiente == PRODUCCION else "PRUEBA-"
    return f"{prueba}{clase}-{documento.letra}-{documento.numero}"


def documentos_pendientes(db: Session, ahora: datetime, limite: int = 20) -> list[int]:
    """What is due: to be sent, issued and waiting for its PDF, or refused or closed and looked for again. The oldest
    first."""
    return list(
        db.scalars(
            select(VentaDocumento.id)
            .where(VentaDocumento.proximo_intento_el <= ahora)
            .order_by(VentaDocumento.proximo_intento_el, VentaDocumento.id)
            .limit(limite)
        )
    )


def apartar(db: Session, documento_id: int, ahora: datetime) -> bool:
    """Take a document that is due, for one worker. If nothing more is heard, it is due again after `_SIN_NOTICIAS`."""
    tomado = db.execute(
        update(VentaDocumento)
        .where(VentaDocumento.id == documento_id, VentaDocumento.proximo_intento_el <= ahora)
        .values(proximo_intento_el=ahora + _SIN_NOTICIAS)
        .execution_options(synchronize_session=False)
    )
    return tomado.rowcount == 1


def guardar_pdf(db: Session, documento_id: int, contenido: bytes) -> None:
    """The issued document as it was printed; it is kept once."""
    _, documento = _tomar_documento(db, documento_id)
    _exigir(documento.estado == EMITIDO, f"document {documento_id} is {documento.estado}, not {EMITIDO}")
    if documento.pdf is None:
        documento.pdf = contenido
    documento.intentos = 0
    documento.proximo_intento_el = None
    documento.ultimo_error = None
    db.flush()


def reintentar_pdf(db: Session, documento_id: int, error: str, cuando: datetime) -> None:
    """The PDF of an issued document did not come: only it is asked for again."""
    _, documento = _tomar_documento(db, documento_id)
    _exigir(documento.estado == EMITIDO, f"document {documento_id} is {documento.estado}, not {EMITIDO}")
    documento.intentos += 1
    documento.ultimo_error = error[:_LARGO_ERROR]
    documento.proximo_intento_el = cuando
    db.flush()


def reintentar_documento(db: Session, documento_id: int, error: str, cuando: Optional[datetime]) -> None:
    """There was no answer, and it stays `enviando`: count it, and when to ask again (None: a person)."""
    _, documento = _tomar_documento(db, documento_id)
    _exigir(documento.estado == ENVIANDO, f"document {documento_id} is {documento.estado}, not {ENVIANDO}")
    if documento.intentos == 0:  # told once, not at every attempt
        _anotar(db, documento.pedido_id, f"La {nombre(documento)} se envió y todavía no hay respuesta")
    documento.intentos += 1
    documento.ultimo_error = error[:_LARGO_ERROR]
    documento.proximo_intento_el = cuando
    db.flush()


def _tomar_documento(db: Session, documento_id: int) -> tuple[VentaPedido, VentaDocumento]:
    pedido_id = db.scalar(select(VentaDocumento.pedido_id).where(VentaDocumento.id == documento_id))
    if pedido_id is None:
        raise PedidoNoEncontrado(f"document {documento_id}")
    pedido = tomar(db, pedido_id)
    documento = db.scalars(
        select(VentaDocumento).where(VentaDocumento.id == documento_id).execution_options(populate_existing=True)
    ).one()
    return pedido, documento


def _mover_documento(documento: VentaDocumento, hacia: str) -> None:
    _exigir(
        hacia in TRANSICIONES_DOCUMENTO[documento.estado],
        f"document {documento.id} cannot go from {documento.estado} to {hacia}",
    )
    documento.estado = hacia
    documento.intentos = 0
    documento.proximo_intento_el = None
    documento.ultimo_error = None


def _emitido(documento: VentaDocumento) -> str:
    prueba = "" if documento.ambiente == PRODUCCION else ", de prueba"
    return f"Se emitió la {_CLASES[documento.clase]} {documento.letra} {documento.numero}{prueba}"


def _emitir(documento: VentaDocumento, qr: Optional[str], comprobante: dict[str, Any]) -> None:
    if distintos := set(comprobante) ^ set(COMPROBANTE):
        raise ValueError(f"an issued document has exactly {COMPROBANTE}: check {sorted(distintos)}")
    _mover_documento(documento, EMITIDO)
    for campo, valor in comprobante.items():
        setattr(documento, campo, valor)
    documento.qr = qr


def _llenar_factura(
    db: Session,
    pedido: VentaPedido,
    documento: VentaDocumento,
    receptor: Receptor,
    cantidades: Optional[Mapping[int, Decimal]],
) -> None:
    _exigir(pedido.estado == CONFIRMADO, f"pedido {pedido.id} is {pedido.estado}, not {CONFIRMADO}")
    _exigir(pedido.pricing_cust_id is not None, f"pedido {pedido.id} has no customer")
    if receptor.cotizacion is None and pedido.moneda != PESOS:
        raise ValueError(f"pedido {pedido.id} is in {pedido.moneda}: its rate is missing")
    pedidas = _elegir(por_facturar(db, pedido.id), cantidades, f"pedido {pedido.id} has nothing left to invoice")
    documento.receptor_cust_id = pedido.pricing_cust_id
    documento.receptor_documento_tipo = receptor.documento_tipo
    documento.receptor_documento = receptor.documento
    documento.receptor_condicion_iva = receptor.condicion_iva
    documento.moneda = pedido.moneda
    documento.cotizacion = Decimal(1) if receptor.cotizacion is None else receptor.cotizacion
    _llenar(db, documento, {ln.id: ln for ln in pedido.lineas}, pedidas)


def _llenar_nota(
    db: Session, factura: VentaDocumento, nota: VentaDocumento, cantidades: Optional[Mapping[int, Decimal]]
) -> None:
    _exigir((factura.clase, factura.estado) == (FACTURA, EMITIDO), f"document {factura.id} is not an issued invoice")
    lineas = {ln.pedido_linea_id: ln for ln in factura.lineas}
    pedidas = _elegir(por_acreditar(db, factura.id), cantidades, f"invoice {factura.id} has nothing left to credit")
    if None in lineas and cantidades is None:
        # The sale was corrected after this invoice was refused, and it had been issued: its lines have no line there
        # to be told apart by. The note is of the whole.
        lineas = {ln.id: ln for ln in factura.lineas}
        pedidas = {ln.id: ln.cantidad for ln in factura.lineas}
    for campo in (
        "receptor_cust_id",
        "receptor_documento_tipo",
        "receptor_documento",
        "receptor_condicion_iva",
        "moneda",
        "cotizacion",
    ):
        setattr(nota, campo, getattr(factura, campo))
    _llenar(db, nota, lineas, pedidas)


def _elegir(
    restos: dict[int, Decimal], cantidades: Optional[Mapping[int, Decimal]], nada: str
) -> Mapping[int, Decimal]:
    _exigir(bool(restos), nada)
    if cantidades is None:
        return restos
    if not cantidades or any(cantidad <= 0 for cantidad in cantidades.values()):
        raise ValueError("every quantity has to be more than zero, and there has to be one")
    for linea_id, cantidad in cantidades.items():
        resto = restos.get(linea_id, Decimal(0))
        _exigir(cantidad <= resto, f"line {linea_id}: {cantidad} is more than the {resto} left")
    return cantidades


def _llenar(
    db: Session,
    documento: VentaDocumento,
    lineas: Mapping[int, VentaPedidoLinea | VentaDocumentoLinea],
    cantidades: Mapping[int, Decimal],
) -> None:
    if documento.id is None:
        documento.estado = ENVIANDO
        db.add(documento)
    else:
        _mover_documento(documento, ENVIANDO)
        documento.lineas.clear()
        db.flush()  # out before the new ones, which have the same numbers
    documento.proximo_intento_el = datetime.now(UTC)  # `odoo.invoices` takes it from here
    for renglon, (linea_id, linea) in enumerate(((i, ln) for i, ln in lineas.items() if i in cantidades), start=1):
        documento.lineas.append(
            VentaDocumentoLinea(
                renglon=renglon,
                pedido_linea_id=linea.pedido_linea_id if isinstance(linea, VentaDocumentoLinea) else linea_id,
                item_id=linea.item_id,
                descripcion=linea.descripcion,
                cantidad=cantidades[linea_id],
                precio_neto=linea.precio_neto,
                waived_price=linea.waived_price,
                iva=linea.iva,
            )
        )
    db.flush()


# --- Its stock in GBP --------------------------------------------------------------------------------------------


def mover_stock(
    db: Session,
    pedido_id: int,
    desde: str,
    hacia: str,
    *,
    error: Optional[str] = None,
    proximo_intento_el: Optional[datetime] = None,
    **datos: Any,
) -> VentaPedido:
    """Move the stock step, only if it is still `desde`, with what that step brings (`datos`: which GBP document, or
    its number). Only from `pendiente` it can be told that none goes with it (`no_aplica`), and it can be taken back."""
    pedido = tomar(db, pedido_id)
    _exigir(pedido.stock_estado == desde, f"the stock of pedido {pedido_id} is {pedido.stock_estado}, not {desde}")
    _exigir(hacia in TRANSICIONES_STOCK[desde], f"the stock of pedido {pedido_id} cannot go from {desde} to {hacia}")
    if ajenos := set(datos) - _DATOS_STOCK.get(hacia, set()):
        raise ValueError(f"{sorted(ajenos)} do not belong to {hacia}")
    if hacia == ENVIANDO:
        _exigir(pedido.estado == CONFIRMADO, f"pedido {pedido_id} is {pedido.estado}, not {CONFIRMADO}")
        if pedido.canal == FUERA:
            _exigir_facturado(db, pedido)
    pedido.stock_estado = hacia
    if hacia == PENDIENTE and desde != NO_APLICA:
        pedido.stock_intentos += 1  # GBP did not take it: the count goes on, so a person is told in the end
    elif hacia == CREADO:
        pedido.stock_intentos = 0
    pedido.stock_ultimo_error = error[:_LARGO_ERROR] if error else None
    if hacia == ENVIANDO and proximo_intento_el is None:
        proximo_intento_el = datetime.now(UTC) + _SIN_NOTICIAS
    pedido.stock_proximo_intento_el = proximo_intento_el
    for campo, valor in datos.items():
        setattr(pedido, campo, valor)
    db.flush()
    return pedido


def reintentar_stock(db: Session, pedido_id: int, estado: str, error: str, cuando: Optional[datetime]) -> None:
    """The step failed and stays where it is: count it, and when to try again (None: a person). Not while a GBP
    document may exist unnoticed: that is `incierto`, never another attempt."""
    pedido = tomar(db, pedido_id)
    _exigir(estado in _STOCK_REINTENTABLE, f"{estado} is not a step that can be tried again")
    _exigir(pedido.stock_estado == estado, f"the stock of pedido {pedido_id} is {pedido.stock_estado}, not {estado}")
    _exigir(pedido.estado != ANULADO, f"pedido {pedido_id} is {ANULADO}")
    pedido.stock_intentos += 1
    pedido.stock_ultimo_error = error[:_LARGO_ERROR]
    pedido.stock_proximo_intento_el = cuando
    db.flush()


def _exigir_facturado(db: Session, pedido: VentaPedido) -> None:
    documentos = db.execute(
        select(VentaDocumento.clase, VentaDocumento.estado, VentaDocumento.ambiente).where(
            VentaDocumento.id.in_(en_vigor(db, pedido.id))
        )
    ).all()
    _exigir(not por_facturar(db, pedido.id), f"pedido {pedido.id} is not wholly invoiced")
    _exigir(
        all((d.clase, d.estado, d.ambiente) == (FACTURA, EMITIDO, PRODUCCION) for d in documentos),
        f"pedido {pedido.id} has a document not issued yet, credited or from ARCA's homologation",
    )
