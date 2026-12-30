/**
 * Helpers of the PDF operations list (ODD `vpf-operaciones`, page `VentasFueraOperaciones`): the query of
 * GET /ventas-fuera-pdf/operaciones/listado, the facets it returns and the shape a PDF line takes to open the
 * reused ModalEditarCosto.
 */

/**
 * The Costo D factor of a document: 1 + the Costo D % in force on its date (a dated admin constant, Admin → Constantes
 * Pricing), as the list sends it (`operacion.costo_d_factor`, backend app/services/costo_d.py). Null when it did not
 * come: the Costo D is then unknown, never a guessed fixed value.
 */
export function factorCostoD(operacion) {
  const factor = Number(operacion?.costo_d_factor);
  return factor > 0 ? factor : null;
}

export const PAGE_SIZE = 50;

/** Why a line has no product, as the listado and /sin-producto/resumen name it. */
export const CAUSAS_SIN_PRODUCTO = {
  sin_codigo_manual: 'Artículo manual, sin código',
  sin_codigo: 'Sin código en el PDF',
  codigo_no_encontrado: 'Código que no está en el catálogo',
};

/** How the line got its product (`item_origen`); the code match is the normal case and says nothing. */
export const ORIGEN_PRODUCTO = {
  prefijo: 'Por el inicio del artículo',
  mapeo: 'Producto recordado',
  manual: 'Producto asignado a mano',
};

export const ORDENES = [
  { value: 'fecha_desc', label: 'Más nuevas primero' },
  { value: 'fecha_asc', label: 'Más viejas primero' },
  { value: 'importe_desc', label: 'Mayor importe' },
  { value: 'markup_asc', label: 'Menor markup' },
];

/**
 * The listado query: dates, cost basis, page, size and sort always; each filter only when set. `empresas` and
 * `vendedores` are lists (sent as repeated params).
 */
export function buildListadoParams({
  desde,
  hasta,
  empresa = '',
  vendedor = '',
  q = '',
  tipo = '',
  sinProducto = false,
  revisar = false,
  envioPorConfirmar = false,
  mlReinvoiceDoubt = false,
  costo = 'costo_d',
  page = 1,
  pageSize = PAGE_SIZE,
  sort = 'fecha_desc',
}) {
  const params = { desde, hasta };
  if (empresa) params.empresas = [empresa];
  if (vendedor) params.vendedores = [vendedor];
  if (q.trim()) params.q = q.trim();
  if (tipo) params.tipo = tipo;
  if (sinProducto) params.sin_producto = true;
  if (revisar) params.revisar = true;
  if (envioPorConfirmar) params.envio_por_confirmar = true;
  if (mlReinvoiceDoubt) params.ml_reinvoice_doubt = true;
  return { ...params, costo, page, page_size: pageSize, sort };
}

/** A facet list as FacetChips takes it. Accepts `[{valor, cantidad}]`, plain names, or a `{name: count}` map. */
export function facetas(raw) {
  if (!raw) return { options: [], counts: {} };
  if (!Array.isArray(raw)) return { options: Object.keys(raw), counts: { ...raw } };
  const options = [];
  const counts = {};
  for (const item of raw) {
    const valor = typeof item === 'string' ? item : (item.valor ?? item.value ?? item.nombre);
    if (valor === null || valor === undefined) continue;
    options.push(valor);
    counts[valor] = typeof item === 'string' ? undefined : (item.cantidad ?? item.count);
  }
  return { options, counts };
}

/**
 * Which figures the user sees (metricas-vendedor-scope S3): cost, ganancia (Total Gauss, sell out, Total c/ SO) and
 * markup (Markup, Markup c/ SO) each by its own permission. The API blanks the rest; the page drops their columns.
 */
export function figurasVisibles(tienePermiso) {
  return {
    costo: tienePermiso('ventas_fuera.ver_costo'),
    ganancia: tienePermiso('ventas_fuera.ver_ganancia'),
    markup: tienePermiso('ventas_fuera.ver_markup'),
  };
}

/**
 * A PDF line in the fields ModalEditarCosto reads. `costo_unitario` (the value the modal starts from) is the unit
 * Precio Costo, so saving it unchanged with the optional % at 0 (owner L4) keeps today's Costo D; `costo_pesos_sin_iva` is the line's
 * current Costo D. Without `ventas_fuera.ver_costo` the line has no cost (null): both stay null, never a 0.
 */
export function lineaParaModalCosto(linea, operacion) {
  const cantidad = Number(linea.cantidad) || 0;
  const divisor = cantidad || 1;
  const precio = Number(linea.precio) || 0;
  const sinCosto = linea.precio_costo === null || linea.precio_costo === undefined;
  const precioCosto = Number(linea.precio_costo) || 0;
  const envio = Boolean(linea.sin_costo_d); // a shipping line: its cost as is, never × Costo D
  const factor = factorCostoD(operacion);
  return {
    codigo_item: linea.codigo,
    fecha: operacion.fecha,
    descripcion: linea.articulo,
    cantidad: linea.cantidad,
    precio_unitario_sin_iva: precio / divisor,
    precio_final_sin_iva: precio,
    costo_unitario: sinCosto ? null : precioCosto / divisor,
    // Unknown without a cost, or without the Costo D factor of its date (never a guessed one).
    costo_pesos_sin_iva:
      sinCosto || (!envio && factor === null) ? null : Math.round(precioCosto * (envio ? 1 : factor) * 100) / 100,
    // The modal's preview then shows the cost as is, without Costo D.
    sin_costo_d: envio,
    // The document's Costo D factor, for the modal's preview and profit.
    costo_d_factor: factor,
  };
}

/**
 * Where a Tienda Nube shipping line's cost comes from (`fuente_costo_envio` of the list, computed at read time): the
 * carrier's real charge or an estimate from earlier shipments; `pendiente` when the stored cost is not today's.
 */
export const FUENTES_COSTO_ENVIO = {
  real_flex: 'costo real (etiqueta Flex)',
  real_enviopack: 'costo real (cargo EnvioPack)',
  real_manual: 'costo real (envío cargado a mano, atado a esta venta)',
  estimado_cp: 'costo estimado (envíos previos al mismo código postal)',
  estimado_cordon: 'costo estimado (envíos previos al mismo cordón)',
  estimado_localidad: 'costo estimado (envíos previos a la misma localidad)',
  pendiente: 'el costo guardado no es el actual, falta recalcularlo',
  desconocido: 'costo desconocido (todavía no hay etiqueta, cargo ni envíos previos a ese destino)',
  manual: 'costo cargado a mano, es el de todo el envío',
};

/** How a sale's own shipment was tied to it (`envio_vinculado.via`). */
export const VIAS_ENVIO = {
  pedido: 'Mismo número de pedido',
  cliente: 'Mismo cliente, confirmado a mano',
  venta: 'Cargado desde la venta en Pricing',
};

/** The lines the document brings: without the "Gastos de envío" row the API adds for a shipment it does not charge. */
export const lineasPropias = (operacion) => (operacion.lineas || []).filter((l) => !l.envio_vinculado);

// The GBP "Descuento cupon tienda nube" items (backend `DESCUENTOS_SIN_COSTO`): a discount, never a product.
export const ITEMS_CUPON = [2956, 4709];
const TITULO_CUPON_LINEA = 'Descuento cupón Tienda Nube: baja el valor de la factura y no tiene costo';
export const TITULO_CUPON = 'Descuento cupón Tienda Nube: ya restado de la venta; no tiene costo';

/**
 * The cost cell's tooltip: the shipping cost's source on a shipping line, what a coupon line is, else the PDF's
 * Precio Costo (`formato`).
 */
export function tituloCosto(linea, formato) {
  const fuente = FUENTES_COSTO_ENVIO[linea.fuente_costo_envio];
  if (fuente) return `Envío: ${fuente}`;
  if (ITEMS_CUPON.includes(linea.item_id)) return TITULO_CUPON_LINEA;
  return linea.precio_costo_pdf != null ? `Precio Costo del PDF: ${formato(linea.precio_costo_pdf)}` : undefined;
}

const CHIP_ENVIO = {
  real: { texto: 'Envío real', tone: 'success' },
  estimado: { texto: 'Envío estimado', tone: 'info' },
  pendiente: { texto: 'Envío a recalcular', tone: 'warning' },
  desconocido: { texto: 'Envío sin costo', tone: 'warning' },
  manual: { texto: 'Envío manual', tone: 'neutral' },
};

/**
 * The order's shipping chip: where the cost of the line carrying its shipment comes from (real carrier charge,
 * estimate from earlier shipments, unknown, or stored but out of date), with the line tooltip's text. Null when no
 * line carries a source (no shipment, a manual cost, or the source could not be read).
 */
export function envioDe(operacion) {
  const linea = (operacion.lineas || []).find((l) => FUENTES_COSTO_ENVIO[l.fuente_costo_envio]);
  if (!linea) return null;
  const fuente = linea.fuente_costo_envio;
  const clase = fuente.startsWith('real_') ? 'real' : fuente.startsWith('estimado_') ? 'estimado' : fuente;
  return { ...CHIP_ENVIO[clase], titulo: `Envío: ${FUENTES_COSTO_ENVIO[fuente]}` };
}

/** What the order's Tienda Nube coupon took off (negative, its lines added), or null without one. */
export function cuponDe(operacion) {
  const lineas = (operacion.lineas || []).filter((l) => ITEMS_CUPON.includes(l.item_id));
  return lineas.length ? lineas.reduce((total, l) => total + (Number(l.precio) || 0), 0) : null;
}

/** Why a line's sell out is pending (`sell_out_pendiente`): a percentage campaign waits for its cost. */
export const PENDIENTE_TITULO = 'Sell out pendiente: la línea está sin costo y una campaña por % lo necesita para calcularlo';

/**
 * The ARS sell out of a line, a document or the totals as Ventas ML writes it: `≈` while the rate is an estimate,
 * 'a definir' while a USD sell out has no rate yet, '—' when none applies (never $ 0 for a missing one).
 */
export function textoSellOut(registro, dinero) {
  if (registro.sell_out_ars != null) return `${registro.sell_out_estimado ? '≈ ' : ''}${dinero(registro.sell_out_ars)}`;
  return registro.sell_out_estimado ? 'a definir' : '—';
}

const USD = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** The USD campaigns' part (`sell_out_usd`) as `USD 3,00`, or null when no USD campaign credited it. */
export function usdSellOut(registro) {
  const valor = registro.sell_out_usd;
  if (valor == null) return null;
  return `${valor < 0 ? '-' : ''}USD ${USD.format(Math.abs(valor))}`;
}

const ML_DOUBTS = {
  other_customer: 'la factura nueva está a nombre de otro cliente',
  other_total: 'el importe no es el mismo',
  several_candidates: 'hay más de una factura o nota de crédito que puede ser',
  own_order: 'la factura nueva tiene su propio pedido',
  late: 'pasaron más de 7 días desde la nota de crédito',
};

/** What to say of an invoice that repeats a Mercado Libre sale (`ml_reinvoice`), or null. */
export function mlReinvoiceOf({ ml_reinvoice: link }) {
  if (!link) return null;
  const sale = `${link.orders.length === 1 ? 'la venta' : 'las ventas'} de Mercado Libre ${link.orders.join(', ')}`;
  if (link.doubt) {
    return {
      tone: 'warning',
      label: '¿Refactura de ML?',
      title: `¿Es la refactura de ${sale}?`,
      detail: `No es seguro: ${ML_DOUBTS[link.doubt] ?? 'falta un dato'}. Mientras tanto suma acá.`,
    };
  }
  const title = `Es la refactura de ${sale}`;
  if (link.counted_in_ml) {
    return { tone: 'info', label: 'Ya suma en ML', title, detail: 'Esa venta ya suma en Mercado Libre: esta factura no suma en los totales ni en Métricas.' };
  }
  return { tone: 'neutral', label: 'Refactura de ML', title, detail: 'Esa venta está cancelada, devuelta o no está en Mercado Libre: suma esta factura.' };
}
