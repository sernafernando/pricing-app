"""Invoicing a venta por fuera from its screen (odoo-roadmap track C, P6): what can be invoiced and why not, and the
invoice and credit note that the operator asks for.

A document is written down, and the `odoo.invoices` job sends it (`services/ventas_documentos_envio`). So the request
answers at once, and closing the page changes nothing. Only `cerrar` calls Odoo, to read.

- ARCA's homologation only: with any other `ODOO_ARCA_AMBIENTE` nothing is invoiced. Production needs its own change.
- One sale, one invoice: asking again, from another tab or another person, finds the same document. A refused one is
  sent again with its own `clave`, never as a new one.
- Its credit note leaves the sale without an invoice, and somebody says how it goes on: opened again to correct its data
  and invoice it (`abrir`), or annulled (`anular`). Neither the note nor a new invoice touch its shipment.
- One that waits for a person: the administrators of Odoo, who were told, ask for it again or close it with a note.
- With `own_key` on, each one goes with the Odoo key of who asked for it, and without one nothing is asked for. Who
  invoices and has a key takes over, asking again, one whose person lost it.
- Why one cannot be invoiced, and its receiver's data: `services/ventas_fuera_motivos`.
- A test invoice never discounts real stock: the sale's stock step is left in `no_aplica`.
- Whole invoices and whole credit notes. The tables take parts; no screen offers them.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.sse import sse_publish_bg
from app.models.usuario import Usuario
from app.models.venta_pedido import (
    ANULADO,
    BORRADOR,
    CONFIRMADO,
    EMITIDO,
    ENVIANDO,
    FACTURA,
    HOMOLOGACION,
    NO_APLICA,
    NOTA_CREDITO,
    PENDIENTE,
    RECHAZADO,
    VIVOS,
    VentaDocumento,
    VentaDocumentoLinea,
    VentaPedido,
    VentaPedidoLinea,
)
from app.schemas.ventas_fuera_facturas import DocumentoOut, DocumentosOut, ReceptorOut
from app.schemas.ventas_fuera_pedidos import PedidoOut
from app.services import (
    document_history,
    sale_shipping_charge,
    sale_units,
    ventas_documentos_envio,
    ventas_fuera_motivos,
    sale_shipments,
    ventas_fuera_pedidos,
    ventas_pedidos,
)
from app.services import ventas_fuera_precios as precios
from app.services.afip_service import canonical_condicion_iva
from app.services.document_history import SALES_ORDER
from app.services.odoo import clientes_reglas, own_key
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo import facturas as facturas_odoo
from app.services.odoo.facturas import AmbienteInesperado, NoSeCierra
from app.services.odoo.rpc import OdooError, OdooMetodoInexistente, OdooNoConfigurado, OdooNoResponde
from app.services.permisos_service import PermisosService
from app.services.ventas_fuera_pedidos import CambioAjeno, DatosInvalidos
from app.services.ventas_pedidos import CambioInvalido, PedidoNoEncontrado, Receptor

PERMISO_FACTURAR = "ventas_fuera.issue_invoices"


class OdooNoContesta(RuntimeError):
    """Odoo did not answer, or answered with an error: nothing was changed."""


class SinPermiso(PermissionError):
    """This person may not do that with the document."""


class SinPdf(LookupError):
    """The document does not exist, or its PDF has not arrived yet."""


# --- What the box shows ------------------------------------------------------------------------------------------


def ver(db: Session, usuario: Usuario, pedido_id: int) -> DocumentosOut:
    return _vista(db, usuario, ventas_fuera_pedidos.exigir_acceso(db, usuario, pedido_id))


def _vista(db: Session, usuario: Usuario, pedido: VentaPedido) -> DocumentosOut:
    documentos = db.execute(
        select(VentaDocumento, VentaDocumento.pdf.is_not(None))
        .where(VentaDocumento.pedido_id == pedido.id)
        .options(selectinload(VentaDocumento.lineas))
        .order_by(VentaDocumento.id)
        .execution_options(populate_existing=True)
    ).all()
    permisos = PermisosService(db)
    puede = permisos.tiene_permiso(usuario, PERMISO_FACTURAR)
    resuelve = permisos.tiene_permiso(usuario, PERMISO_GESTIONAR)
    sin_efecto = ventas_pedidos.acreditadas(db, pedido.id)
    factura = next(
        (d for d, _ in documentos if d.clase == FACTURA and d.estado in VIVOS and d.id not in sin_efecto), None
    )
    por_decidir = _por_decidir(pedido, [d for d, _ in documentos], sin_efecto)
    cliente = ventas_fuera_motivos.leer_cliente(db, pedido.pricing_cust_id)
    motivos = (
        [] if factura or por_decidir or pedido.estado == ANULADO else ventas_fuera_motivos.motivos(db, pedido, cliente)
    )
    acreditadas = {d.origen_id for d, _ in documentos if d.clase == NOTA_CREDITO and d.estado in VIVOS}
    autores = _nombres(db, {u for d, _ in documentos for u in (d.creado_por_usuario_id, d.resuelto_por_usuario_id)})
    return DocumentosOut(
        ambiente=settings.ODOO_ARCA_AMBIENTE,
        actualizado_el=pedido.actualizado_el,
        puede_facturar=puede
        and factura is None
        and not por_decidir
        and not motivos
        and pedido.estado in (BORRADOR, CONFIRMADO),
        sale_state=pedido.estado,
        needs_decision=por_decidir,
        can_cancel=pedido.estado != ANULADO and factura is None and pedido.stock_estado in (NO_APLICA, PENDIENTE),
        motivos=motivos,
        receptor=_receptor_a_la_vista(cliente, factura),
        total=_totales(pedido.lineas).total,
        documentos=[
            _documento(
                d,
                tiene_pdf,
                puede and _se_puede_acreditar(d) and d.id not in acreditadas,
                resuelve,
                resuelve or (own_key.is_on() and puede),
                autores,
            )
            for d, tiene_pdf in documentos
        ],
    )


def _por_decidir(pedido: VentaPedido, documentos: list[VentaDocumento], sin_efecto: set[int]) -> bool:
    """Its last invoice was credited, and nobody said yet whether the sale goes on."""
    ultima = next((d for d in reversed(documentos) if d.clase == FACTURA), None)
    return pedido.estado == CONFIRMADO and ultima is not None and ultima.id in sin_efecto


def _documento(
    d: VentaDocumento,
    tiene_pdf: bool,
    puede_acreditar: bool,
    resuelve: bool,
    pregunta: bool,
    autores: dict[int, str],
) -> DocumentoOut:
    sin_respuesta, necesita_persona = ventas_pedidos.espera_respuesta(d.estado, d.intentos, d.proximo_intento_el)
    datos = {c: getattr(d, c) for c in ("letra", "numero", "fecha", "cae", "cae_vence", "neto", "importe_iva", "total")}
    if d.total is None:
        totales = _totales(d.lineas)
        datos |= {"neto": totales.neto, "importe_iva": totales.total - totales.neto, "total": totales.total}
    return DocumentoOut(
        id=d.id,
        clase=d.clase,
        origen_id=d.origen_id,
        estado=d.estado,
        sin_respuesta=sin_respuesta,
        necesita_persona=necesita_persona,
        error=d.ultimo_error if d.estado in (ENVIANDO, RECHAZADO) else None,
        motivo=d.credit_reason,
        tiene_pdf=tiene_pdf,
        puede_acreditar=puede_acreditar,
        puede_resolver=resuelve and necesita_persona,
        can_ask_again=pregunta and necesita_persona,
        nota=d.resuelto_nota,
        resuelto_por=autores.get(d.resuelto_por_usuario_id),
        ambiente=d.ambiente,
        creado_por=autores.get(d.creado_por_usuario_id),
        creado_el=d.creado_el,
        **datos,
    )


def _se_puede_acreditar(d: VentaDocumento) -> bool:
    return (d.clase, d.estado, d.ambiente) == (
        FACTURA,
        EMITIDO,
        HOMOLOGACION,
    ) and ventas_fuera_motivos.sin_habilitar() is None


def _totales(lineas: Iterable[VentaPedidoLinea | VentaDocumentoLinea]) -> precios.Totales:
    return precios.sumar([(linea.iva, linea.precio_neto * linea.cantidad) for linea in lineas])


def _nombres(db: Session, ids: set[Optional[int]]) -> dict[int, str]:
    return dict(db.execute(select(Usuario.id, Usuario.nombre).where(Usuario.id.in_(ids - {None}))).tuples().all())


def _receptor_a_la_vista(cliente: Optional[clientes_reglas.Customer], factura: Optional[VentaDocumento]) -> ReceptorOut:
    nombre = cliente.name if cliente else None
    if factura is not None:  # its own copy, whatever changed in the customer since
        return ReceptorOut(
            nombre=nombre,
            documento_tipo=factura.receptor_documento_tipo,
            documento=factura.receptor_documento,
            condicion_iva=factura.receptor_condicion_iva,
        )
    if cliente is None:
        return ReceptorOut()
    documento = clientes_reglas.read_document(cliente.document, cliente.gbp_document_type)
    return ReceptorOut(
        nombre=nombre,
        documento_tipo=documento.type,
        documento=documento.number or cliente.document,
        condicion_iva=canonical_condicion_iva(cliente.condition) or cliente.condition,
    )


# --- What the operator asks for ----------------------------------------------------------------------------------


def facturar(db: Session, usuario: Usuario, pedido_id: int, leido_el: datetime, total: Decimal) -> DocumentosOut:
    """Confirm the sale and leave its invoice ready to be sent, in one step."""
    own_key.require(db, usuario)
    pedido = _tomar(db, usuario, pedido_id)
    suma = _totales(pedido.lineas).total
    factura = _ultimo(db, pedido.id, FACTURA)
    # A credited one is out of the way once the sale was opened again. Until then nothing else is issued.
    if factura is not None and pedido.estado == BORRADOR and factura.id in ventas_pedidos.acreditadas(db, pedido.id):
        factura = None
    if factura is not None and factura.estado in VIVOS:
        # A second click, or somebody else's: the same document.
        if suma != total:
            raise CambioAjeno("Esta venta ya se facturó con otro total. Volvé a abrirla.")
        return _vista(db, usuario, pedido)
    if pedido.estado not in (BORRADOR, CONFIRMADO):
        raise CambioAjeno("Esa venta está anulada.")
    if pedido.actualizado_el != leido_el or suma != total:
        raise CambioAjeno("Alguien cambió esta venta mientras la tenías abierta. Volvé a abrirla.")
    cliente = ventas_fuera_motivos.leer_cliente(db, pedido.pricing_cust_id)
    if problemas := ventas_fuera_motivos.motivos(db, pedido, cliente):
        raise DatosInvalidos(". ".join(m.texto for m in problemas) + ".")
    if pedido.estado == BORRADOR:
        ventas_pedidos.confirmar(db, pedido.id, usuario.id)
    if pedido.stock_estado == PENDIENTE:
        ventas_pedidos.mover_stock(db, pedido.id, PENDIENTE, NO_APLICA)
    documento = clientes_reglas.read_document(cliente.document, cliente.gbp_document_type)
    receptor = Receptor(documento.type, documento.number, canonical_condicion_iva(cliente.condition))
    if factura is not None and factura.estado == RECHAZADO:
        _de_nuevo(db, ventas_pedidos.reenviar(db, factura.id, receptor), usuario)
    else:
        ventas_pedidos.nueva_factura(db, pedido.id, receptor, usuario_id=usuario.id)
    return _guardar(db, usuario, pedido)


def acreditar(db: Session, usuario: Usuario, pedido_id: int, documento_id: int, motivo: str) -> DocumentosOut:
    """Leave the credit note for the whole of an issued invoice ready to be sent."""
    own_key.require(db, usuario)
    pedido = _tomar(db, usuario, pedido_id)
    factura = db.get(VentaDocumento, documento_id, populate_existing=True)
    if factura is None or (factura.pedido_id, factura.clase) != (pedido.id, FACTURA):
        raise PedidoNoEncontrado(documento_id)
    nota = _ultimo(db, pedido.id, NOTA_CREDITO, factura.id)
    if nota is not None and nota.estado in VIVOS:
        return _vista(db, usuario, pedido)
    if factura.estado != EMITIDO:
        raise CambioAjeno("Esa factura no está emitida: no hay nada que acreditar.")
    if not _se_puede_acreditar(factura):
        raise DatosInvalidos(f"{ventas_fuera_motivos.sin_habilitar() or 'Esa factura no es de prueba'}.")
    if nota is not None and nota.estado == RECHAZADO:
        nota = _de_nuevo(db, ventas_pedidos.reenviar(db, nota.id), usuario)
    else:
        nota = ventas_pedidos.nueva_nota_credito(db, factura.id, usuario_id=usuario.id)
    nota.credit_reason = motivo
    return _guardar(db, usuario, pedido)


def abrir(db: Session, usuario: Usuario, pedido_id: int) -> PedidoOut:
    """Back to draft, to correct one whose invoice was refused, or credited: it is invoiced again."""
    pedido = _tomar(db, usuario, pedido_id)
    try:
        ventas_pedidos.abrir_para_editar(db, pedido.id, usuario.id)
    except CambioInvalido as error:
        raise CambioAjeno("Esa venta ya no se puede corregir: está anulada, facturada o facturándose.") from error
    sale_shipping_charge.drop_the_gone(db, pedido)
    db.commit()
    document_history.publish(SALES_ORDER, pedido.id)
    return ventas_fuera_pedidos.leer(db, usuario, pedido.id)


def anular(db: Session, usuario: Usuario, pedido_id: int, motivo: str) -> PedidoOut:
    """There is no sale any more, so its shipment is cancelled too and the units ticked on it are free again, unless
    it is already on its way. Asked again, it is the same."""
    pedido = _tomar(db, usuario, pedido_id)
    if pedido.estado != ANULADO:
        if ventas_pedidos.en_vigor(db, pedido.id):
            raise CambioAjeno(
                "Esta venta está facturada o facturándose: para anularla, primero hacé la nota de crédito."
            )
        try:
            ventas_pedidos.anular(db, pedido.id, usuario.id, motivo)
        except CambioInvalido as error:
            raise CambioAjeno("El stock de esta venta ya se movió en GBP: avisale a Sistemas para anularla.") from error
        cancelados = sale_shipments.cancel_for_sale(db, pedido.id, motivo, usuario.id)
        if not sale_shipments.boxes_left(db, pedido.id):  # those are free when the depot has them back
            sale_units.release(db, pedido.id, usuario.id)
        db.commit()
        document_history.publish(SALES_ORDER, pedido.id)
        if cancelados:
            sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    return ventas_fuera_pedidos.leer(db, usuario, pedido.id)


def preguntar(db: Session, usuario: Usuario, pedido_id: int, documento_id: int) -> DocumentosOut:
    """Ask Odoo now for one that waits for a person: what stopped it was solved there. With each one's
    own key, who invoices takes it over; who only manages Odoo asks for it in the name of who had asked."""
    toma = own_key.is_on() and PermisosService(db).tiene_permiso(usuario, PERMISO_FACTURAR)
    if toma:
        own_key.require(db, usuario)
    elif not PermisosService(db).tiene_permiso(usuario, PERMISO_GESTIONAR):
        raise SinPermiso("No tenés permiso para preguntar de nuevo por este comprobante.")
    pedido, documento = _tomar_sin_respuesta(db, usuario, pedido_id, documento_id)
    ventas_pedidos.preguntar_de_nuevo(db, documento_id, usuario.id)
    if toma:
        documento.creado_por_usuario_id = usuario.id
    return _guardar(db, usuario, pedido)


def cerrar(db: Session, usuario: Usuario, pedido_id: int, documento_id: int, nota: str) -> DocumentosOut:
    """Close one that waits for a person, who found that it was not issued: the sale can be invoiced again. It is closed
    in Odoo first, where nothing can send it afterwards, and here only if Odoo says so. One it has as issued is recorded
    as issued. If this ends before saving, pressing again finds it closed there."""
    own_key.require(db, usuario)
    quien = usuario.id
    _, documento = _tomar_sin_respuesta(db, usuario, pedido_id, documento_id)
    clave = str(documento.clave)
    db.commit()  # nothing is held while Odoo answers
    try:
        comprobante = own_key.act(lambda: _corta(db), quien, lambda persona: facturas_odoo.cerrar(clave, nota, persona))
    except NoSeCierra as error:
        raise CambioAjeno(str(error)) from error
    except OdooMetodoInexistente as error:
        raise OdooNoContesta("Falta actualizar Odoo para poder cerrarla desde acá: no se cerró nada.") from error
    except OdooNoResponde as error:
        raise OdooNoContesta("Odoo no contestó, así que no se cerró. Probá de nuevo en unos minutos.") from error
    except (OdooError, OdooNoConfigurado, AmbienteInesperado) as error:
        raise OdooNoContesta(f"Odoo contestó con un error, así que no se cerró: {error}.") from error
    pedido, _ = _tomar_sin_respuesta(db, usuario, pedido_id, documento_id)
    if comprobante is None:
        ventas_pedidos.resolver_a_mano(db, documento_id, nota, usuario.id)
    else:
        ventas_documentos_envio.registrar(db, documento_id, comprobante)
    return _guardar(db, usuario, pedido)


@contextmanager
def _corta(db: Session) -> Iterator[Session]:
    """The request's session, that holds nothing afterwards."""
    yield db
    db.commit()


def pdf(db: Session, usuario: Usuario, pedido_id: int, documento_id: int) -> tuple[str, bytes]:
    """The document's file name and content."""
    pedido = ventas_fuera_pedidos.exigir_acceso(db, usuario, pedido_id)
    documento = db.get(VentaDocumento, documento_id)
    if documento is None or documento.pedido_id != pedido.id or documento.pdf is None:
        raise SinPdf(documento_id)
    return f"{ventas_pedidos.nombre_impreso(documento)}.pdf", documento.pdf


def _tomar(db: Session, usuario: Usuario, pedido_id: int) -> VentaPedido:
    ventas_fuera_pedidos.exigir_acceso(db, usuario, pedido_id)
    return ventas_pedidos.tomar(db, pedido_id)


def _tomar_sin_respuesta(
    db: Session, usuario: Usuario, pedido_id: int, documento_id: int
) -> tuple[VentaPedido, VentaDocumento]:
    pedido = _tomar(db, usuario, pedido_id)
    documento = db.get(VentaDocumento, documento_id, populate_existing=True)
    if documento is None or documento.pedido_id != pedido.id:
        raise PedidoNoEncontrado(documento_id)
    _, espera = ventas_pedidos.espera_respuesta(documento.estado, documento.intentos, documento.proximo_intento_el)
    if not espera:
        raise CambioAjeno("Ese comprobante ya no espera que lo revise nadie. Volvé a abrir la venta.")
    return pedido, documento


def _ultimo(db: Session, pedido_id: int, clase: str, origen_id: Optional[int] = None) -> Optional[VentaDocumento]:
    """The document that counts: the one in force, or else the newest."""
    de = [VentaDocumento.pedido_id == pedido_id, VentaDocumento.clase == clase]
    vigentes = ventas_pedidos.en_vigor(db, pedido_id)
    if origen_id is not None:
        de.append(VentaDocumento.origen_id == origen_id)
    consulta = select(VentaDocumento).where(*de).order_by(VentaDocumento.id.in_(vigentes).desc())
    return db.scalars(
        consulta.order_by(VentaDocumento.id.desc()).limit(1).execution_options(populate_existing=True)
    ).one_or_none()


def _de_nuevo(db: Session, documento: VentaDocumento, usuario: Usuario) -> VentaDocumento:
    documento.creado_por_usuario_id = usuario.id  # who is told if it goes wrong
    document_history.record(
        db, SALES_ORDER, documento.pedido_id, "Mandó a emitir de nuevo el comprobante", user_id=usuario.id
    )
    return documento


def _guardar(db: Session, usuario: Usuario, pedido: VentaPedido) -> DocumentosOut:
    db.commit()
    document_history.publish(SALES_ORDER, pedido.id)
    return _vista(db, usuario, pedido)
