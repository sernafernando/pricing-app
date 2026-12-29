"""The entry of ventas por fuera in Pricing (odoo-migracion-plan P5), with `ventas_fuera.enter_orders`.

- `GET /ventas-fuera-pedidos/opciones`: the sellers this user may choose, and theirs.
- `GET /ventas-fuera-pedidos/clientes?q=` and `/clientes/{cust_id}`: customers, and whether they can be chosen.
- `GET /ventas-fuera-pedidos/productos?q=`: products with Tienda's Gremio and Sugerido, never their cost;
  `/productos/elegidos?item_id=`: the same for those of a draft that is opened again.
- `POST /ventas-fuera-pedidos/calcular`: what the prices typed are worth, or the order's price or markup spread over
  its lines. It saves nothing.
- `POST /ventas-fuera-pedidos/odoo`: what was chosen goes to Odoo by itself (`services/odoo/on_choice`), and `GET` how it
  is. Neither calls Odoo.
- `GET /ventas-fuera-pedidos`: the loaded sales, searched, filtered and by pages (`services/sales_list`).
- `GET /ventas-fuera-pedidos/{id}`: one of them. Its chat and history: `routers/document_messages`.
- `POST /ventas-fuera-pedidos` and `PUT /ventas-fuera-pedidos/{id}`: save a draft, or correct it whole. 403: another
  seller's; 409: somebody else changed it, or it is not a draft any more; 422: what is wrong, for the operator.
- `GET /ventas-fuera-pedidos/{id}/documentos`: its invoice and credit note, or what is missing to invoice it.
- `POST /ventas-fuera-pedidos/{id}/facturar` and `.../documentos/{doc}/acreditar`, with `ventas_fuera.issue_invoices`:
  202, the `odoo.invoices` job sends it. The same answers as above, 409 and 422 included.
- `POST /ventas-fuera-pedidos/{id}/abrir`: back to draft, to correct one whose invoice was refused or credited.
- `POST /ventas-fuera-pedidos/{id}/anular`: there is no sale any more; its shipment is cancelled if it did not leave.
- `GET /ventas-fuera-pedidos/{id}/envios`, `POST` and `PUT .../envios/{shipping_id}`, with `pedidos.crear_envio_flex`:
  its shipments (`services/sale_shipments`), and what they are charged. `GET .../envios/precio`: what an address would be.
- `GET /ventas-fuera-pedidos/{id}/documentos/{doc}/pdf`: as it was printed, with the mark of a test.

- `POST /ventas-fuera-pedidos/{id}/documentos/{doc}/preguntar` and `.../cerrar`, with `usuarios.gestionar_odoo`: the
  way out of one whose answer never came. 409: Odoo refuses to close it, and says why. 503: Odoo did not answer, or its
  addon is too old. Neither closes anything.

Only `cerrar` calls Odoo, to close the document there. Nothing writes in GBP.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_algun_permiso, require_permiso
from app.api.endpoints.etiquetas_shared import _geocode_envio_manual
from app.core.database import get_db
from app.core.exceptions import ErrorCode, api_error
from app.core.secretos import SecretosNoConfigurados
from app.core.sse import sse_publish_bg
from app.models.usuario import Usuario
from app.schemas.sale_shipments import ChargeQuoteOut, NewShipmentIn, ShipmentIn, ShipmentsOut
from app.schemas.shipping_prices import Size
from app.schemas.ventas_fuera_facturas import AcreditarIn, AnularIn, CerrarIn, DocumentosOut, FacturarIn
from app.schemas.ventas_fuera_pedidos import (
    CalculoIn,
    CalculoOut,
    ClienteOut,
    Id,
    ElegidosIn,
    PaseOut,
    OpcionesOut,
    PedidoCambioIn,
    PedidoNuevoIn,
    PedidoOut,
    PedidosOut,
    ProductoOut,
    SaleState,
)
from app.services import clientes_alta, document_history, sale_shipments, sales_list, serial_loading
from app.services import ventas_fuera_facturas as facturas
from app.services import ventas_fuera_pedidos as servicio
from app.services.etiquetas.zonas_apagadas import FueraDeZona
from app.services.odoo.credenciales import PERMISO_GESTIONAR
from app.services.odoo.own_key import WithoutKey
from app.services.ventas_pedidos import PedidoNoEncontrado

PERMISO = "ventas_fuera.enter_orders"

router = APIRouter(prefix="/ventas-fuera-pedidos", tags=["Ventas por fuera (carga)"])
_puede = require_permiso(PERMISO)
_puede_facturar = require_permiso(facturas.PERMISO_FACTURAR)
_puede_cargar_envio = require_permiso(sale_shipments.PERMISO_CARGAR)
# Who scans the units of a sale sees where it goes (`routers/sale_units`).
_puede_ver_envio = require_algun_permiso([PERMISO, serial_loading.PERMISSION])
_puede_resolver = require_permiso(PERMISO_GESTIONAR)
_puede_preguntar = require_algun_permiso([PERMISO_GESTIONAR, facturas.PERMISO_FACTURAR])  # and `preguntar` says who
_Busqueda = Query(min_length=2, max_length=100, description="At least two characters")


@contextmanager
def _errores() -> Iterator[None]:
    try:
        yield
    except servicio.DatosInvalidos as error:
        raise api_error(422, ErrorCode.VALIDATION_ERROR, str(error)) from error
    except (servicio.VendedorAjeno, servicio.MarkupReservado, facturas.SinPermiso, WithoutKey) as error:
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, str(error)) from error
    except FueraDeZona as error:
        raise HTTPException(409, detail=error.detail) from error
    except servicio.CambioAjeno as error:
        raise api_error(409, ErrorCode.CONFLICT, str(error)) from error
    except PedidoNoEncontrado as error:
        raise api_error(404, ErrorCode.NOT_FOUND, "Esa venta no existe.") from error
    except facturas.OdooNoContesta as error:
        raise api_error(503, ErrorCode.INTERNAL_ERROR, str(error)) from error
    except SecretosNoConfigurados as error:
        raise api_error(503, ErrorCode.INTERNAL_ERROR, "La conexión con Odoo no está configurada.") from error
    except facturas.SinPdf as error:
        raise api_error(404, ErrorCode.NOT_FOUND, "Ese comprobante todavía no tiene PDF.") from error


@router.get("/opciones", response_model=OpcionesOut)
def opciones(db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)) -> OpcionesOut:
    """The sellers this user may choose, by the same rule as the customer window."""
    return OpcionesOut(**clientes_alta.opciones_vendedor(db, usuario), ver_markup=servicio.ve_markup(db, usuario))


@router.get("/clientes", response_model=list[ClienteOut], dependencies=[Depends(_puede)])
def clientes(q: str = _Busqueda, db: Session = Depends(get_db)) -> list[ClienteOut]:
    """Customers by name, document, address or number, as in Clientes."""
    return servicio.buscar_clientes(db, q)


@router.get("/clientes/{cust_id}", response_model=ClienteOut, dependencies=[Depends(_puede)])
def cliente(cust_id: Id, db: Session = Depends(get_db)) -> ClienteOut:
    """One customer, as the search shows it: the one just created, or found by its document."""
    encontrado = servicio.leer_cliente(db, cust_id)
    if encontrado is None:
        raise api_error(404, ErrorCode.NOT_FOUND, "Ese cliente no existe.")
    return encontrado


@router.get("/productos", response_model=list[ProductoOut])
def productos(
    q: str = _Busqueda, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)
) -> list[ProductoOut]:
    """Products by code or description, with today's prices of Tienda."""
    return servicio.buscar_productos(db, usuario, q)


@router.get("/productos/elegidos", response_model=list[ProductoOut])
def productos_elegidos(
    item_id: list[Id] = Query(min_length=1, max_length=200),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(_puede),
) -> list[ProductoOut]:
    """The products of a draft that is opened again, with their prices of now."""
    return servicio.leer_productos(db, usuario, item_id)


@router.post("/calcular", response_model=CalculoOut)
def calcular(datos: CalculoIn, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)) -> CalculoOut:
    """The lines' prices in every way and the order's totals, as they will be saved and invoiced."""
    with _errores():
        return servicio.calcular(db, usuario, datos)


@router.post("/odoo", response_model=PaseOut, status_code=status.HTTP_202_ACCEPTED)
def pasar_a_odoo(datos: ElegidosIn, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)) -> PaseOut:
    """The customer and products just chosen: the ones that are not in Odoo go by themselves, nobody waits for it."""
    return servicio.pasar_a_odoo(db, usuario, datos.cust_id, datos.item_ids)


@router.get("/odoo", response_model=PaseOut, dependencies=[Depends(_puede)])
def estado_en_odoo(
    cust_id: Optional[Id] = None,
    item_id: list[Id] = Query(default=[], max_length=200),
    db: Session = Depends(get_db),
) -> PaseOut:
    """Which of them are not in Odoo yet, and why."""
    return servicio.estado_en_odoo(db, cust_id, item_id)


@router.get("", response_model=PedidosOut)
def listar(
    q: str = Query("", max_length=100, description="Customer, CUIT or DNI, number of the sale or of its invoice"),
    state: Optional[SaleState] = None,
    no_shipment: bool = Query(False, description="Only the ones without a shipment in circulation"),
    seller_id: Optional[int] = Query(None, ge=1, lt=2**31),
    date_from: Optional[date] = None,
    date_to: Optional[date] = Query(None, le=date(2100, 1, 1)),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, lt=2**31),
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(_puede),
) -> PedidosOut:
    """The loaded sales, newest first; a user with a seller of their own sees only theirs."""
    filters = sales_list.Filters(q, state, no_shipment, seller_id, date_from, date_to, limit, offset)
    return sales_list.read(db, usuario, filters)


@router.get("/{pedido_id}", response_model=PedidoOut)
def leer(pedido_id: Id, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)) -> PedidoOut:
    """One sale, for a link that opens it."""
    with _errores():
        return servicio.leer(db, usuario, pedido_id)


@router.post("", response_model=PedidoOut, status_code=status.HTTP_201_CREATED)
def crear(datos: PedidoNuevoIn, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)) -> PedidoOut:
    """Save a new draft. With the `request_key` of one that was saved, it is that one."""
    with _errores():
        return servicio.crear(db, usuario, datos)


@router.put("/{pedido_id}", response_model=PedidoOut)
def corregir(
    pedido_id: Id, datos: PedidoCambioIn, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)
) -> PedidoOut:
    """Replace a draft's customer, seller and lines, if nobody else changed it meanwhile."""
    with _errores():
        return servicio.corregir(db, usuario, pedido_id, datos, datos.actualizado_el)


@router.get("/{pedido_id}/documentos", response_model=DocumentosOut)
def documentos(pedido_id: Id, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)) -> DocumentosOut:
    """The sale's invoice and credit note, and whether it can be invoiced or why not."""
    with _errores():
        return facturas.ver(db, usuario, pedido_id)


@router.post("/{pedido_id}/facturar", response_model=DocumentosOut, status_code=status.HTTP_202_ACCEPTED)
def facturar(
    pedido_id: Id, datos: FacturarIn, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede_facturar)
) -> DocumentosOut:
    """Confirm the sale and ask for its invoice. Asked again, it is the same one; a refused one is sent again."""
    with _errores():
        return facturas.facturar(db, usuario, pedido_id, datos.actualizado_el, datos.total)


@router.post(
    "/{pedido_id}/documentos/{documento_id}/acreditar",
    response_model=DocumentosOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def acreditar(
    pedido_id: Id,
    documento_id: Id,
    datos: AcreditarIn,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(_puede_facturar),
) -> DocumentosOut:
    """Ask for the credit note of the whole of an issued invoice."""
    with _errores():
        return facturas.acreditar(db, usuario, pedido_id, documento_id, datos.motivo)


@router.post(
    "/{pedido_id}/documentos/{documento_id}/preguntar",
    response_model=DocumentosOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def preguntar(
    pedido_id: Id, documento_id: Id, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede_preguntar)
) -> DocumentosOut:
    """Ask Odoo again, now, for a document that waits for a person."""
    with _errores():
        return facturas.preguntar(db, usuario, pedido_id, documento_id)


@router.post("/{pedido_id}/documentos/{documento_id}/cerrar", response_model=DocumentosOut)
def cerrar(
    pedido_id: Id,
    documento_id: Id,
    datos: CerrarIn,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(_puede_resolver),
) -> DocumentosOut:
    """Close a document that waits for a person and was not issued, in Odoo and here. One that Odoo has as issued comes back `emitido`."""
    with _errores():
        return facturas.cerrar(db, usuario, pedido_id, documento_id, datos.nota)


@router.post("/{pedido_id}/abrir", response_model=PedidoOut)
def abrir(pedido_id: Id, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)) -> PedidoOut:
    """Back to draft, to correct a sale whose invoice was refused, or credited."""
    with _errores():
        return facturas.abrir(db, usuario, pedido_id)


@router.post("/{pedido_id}/anular", response_model=PedidoOut)
def anular(
    pedido_id: Id, datos: AnularIn, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)
) -> PedidoOut:
    """Annul a sale that is not invoiced, or whose invoice was credited, and cancel its shipment."""
    with _errores():
        return facturas.anular(db, usuario, pedido_id, datos.motivo)


@router.get("/{pedido_id}/envios", response_model=ShipmentsOut)
def envios(pedido_id: Id, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede_ver_envio)) -> ShipmentsOut:
    """The sale's shipments, and what the window that loads one needs. The depot, which scans the sale, reads them too."""
    with _errores():
        return sale_shipments.view(db, usuario, pedido_id)


@router.get("/{pedido_id}/envios/precio", response_model=ChargeQuoteOut, dependencies=[Depends(_puede_cargar_envio)])
def precio_envio(
    pedido_id: Id,
    zip_code: str = Query("", max_length=50),
    transporte_id: Optional[Id] = None,
    size: Optional[Size] = None,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(_puede),
) -> ChargeQuoteOut:
    """What the customer would be charged for a shipment to that address."""
    with _errores():
        return sale_shipments.quote(db, usuario, pedido_id, zip_code, transporte_id, size)


@router.post(
    "/{pedido_id}/envios",
    response_model=ShipmentsOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_puede_cargar_envio)],
)
def cargar_envio(
    pedido_id: Id,
    datos: NewShipmentIn,
    tareas: BackgroundTasks,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(_puede),
) -> ShipmentsOut:
    """Load the sale's shipment. 409: it has one already, and `another` does not say that it is on purpose."""
    with _errores():
        envio = sale_shipments.load(db, usuario, pedido_id, datos)
        return _envio_guardado(db, usuario, pedido_id, envio.shipping_id, datos, tareas, ubicar=True)


@router.put(
    "/{pedido_id}/envios/{shipping_id}",
    response_model=ShipmentsOut,
    dependencies=[Depends(_puede_cargar_envio)],
)
def corregir_envio(
    pedido_id: Id,
    shipping_id: str,
    datos: ShipmentIn,
    tareas: BackgroundTasks,
    db: Session = Depends(get_db),
    usuario: Usuario = Depends(_puede),
) -> ShipmentsOut:
    """Correct a shipment that nobody scanned nor sent yet."""
    with _errores():
        _, ubicar = sale_shipments.correct(db, usuario, pedido_id, shipping_id, datos)
        return _envio_guardado(db, usuario, pedido_id, shipping_id, datos, tareas, ubicar=ubicar)


def _envio_guardado(
    db: Session,
    usuario: Usuario,
    pedido_id: int,
    shipping_id: str,
    datos: ShipmentIn,
    tareas: BackgroundTasks,
    *,
    ubicar: bool,
) -> ShipmentsOut:
    """Save it, tell the open screens, and look for its place on the map after answering."""
    db.commit()
    document_history.publish(document_history.SALES_ORDER, pedido_id)
    sse_publish_bg("etiquetas:changed", {"hint": "reload"})
    vista = sale_shipments.view(db, usuario, pedido_id)
    if ubicar:
        db.close()  # the background tasks run before `get_db` gives the connection back
        tareas.add_task(
            _geocode_envio_manual,
            shipping_id=shipping_id,
            street_name=datos.street_name,
            street_number=datos.street_number,
            city_name=datos.city_name,
            transporte_id=datos.transporte_id,
            zip_code=datos.zip_code,
        )
    return vista


@router.get("/{pedido_id}/documentos/{documento_id}/pdf", response_class=Response)
def documento_pdf(
    pedido_id: Id, documento_id: Id, db: Session = Depends(get_db), usuario: Usuario = Depends(_puede)
) -> Response:
    """The issued document as it was printed."""
    with _errores():
        nombre, contenido = facturas.pdf(db, usuario, pedido_id, documento_id)
    return Response(
        contenido,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{nombre}"', "Cache-Control": "private, no-store"},
    )
