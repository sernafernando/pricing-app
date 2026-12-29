/**
 * The lines of the Nuevo tactical screen: their state, what each can charge at most, what stops a save, and the
 * body of `POST /tacticals` (handoffs/tactical-tarea.md, API contract). Pure functions, no React.
 *
 * A line is `{ id, alcance, productos, facturas, marca, categoria, monto, modo, topeUnidades, topeMonto, compartido,
 * reparto }`:
 * `productos` are catalog rows (`item_id`, `codigo`, `descripcion`), `facturas` Compras operations (`id` is the
 * pedido_compra_id; their own `facturas` are the invoices linked to it, and `facturasCt` the CT ids of the ones the
 * line is limited to, or null for all of them), `monto`/`topeUnidades`/`topeMonto` the text as typed, `modo` `por_unidad` | `porcentaje` |
 * `monto_total`, `compartido` whether a line with several products shares one cap, and `reparto` how a sell out total
 * amount is split among the line's products (`REPARTOS`, '' until chosen).
 */

import { listaConProblema, listaDelContrato, tieneAlgunMonto, vaciosDe } from './facturaItems';
import { ALCANCE_INICIAL, ALCANCE_POR_TIENDA, alcanceDelContrato, mlSinTienda } from './tacticalTiendas';

let siguienteId = 0;

/**
 * How a sell out total amount is split among the products of its line, as `reparto_criterio` (S1): equal parts, by
 * the units sold in the tactical's dates (it follows sales and returns), or by each product's cost.
 */
export const REPARTOS = [
  { value: 'iguales', label: 'Partes iguales por modelo' },
  { value: 'unidades', label: 'Según unidades vendidas' },
  { value: 'costo', label: 'Proporcional al costo' },
];

/**
 * An invoice line paid by % or per unit shows its items grid (sell in factura items): a value per item or group, the
 * line's value being "Resto de la factura". A whole-invoice total keeps today's path and has no grid.
 */
export const conGrilla = (linea) => linea.alcance === 'factura' && linea.modo !== 'monto_total';

const facturaPorUnidad = (linea) => conGrilla(linea) && linea.modo === 'por_unidad';

/**
 * Whether a line asks for an amount of its own. A per-unit invoice line does not (owner 2026-12-29): each product, or
 * group, has its own. One stored with an amount (`montoGuardado`) keeps showing it, editable.
 */
export const pideMonto = (linea) => !facturaPorUnidad(linea) || Boolean(linea.montoGuardado);

/** A per-unit invoice line with no amount of its own: a product left empty gets no discount. */
export const sinMontoPropio = (linea) =>
  facturaPorUnidad(linea) && (!linea.montoGuardado || String(linea.monto ?? '').trim() === '');

/** The line's amount: null when it has none, also when a hidden one is left from another kind. */
export const montoDe = (linea) => (sinMontoPropio(linea) ? null : numeroDe(linea.monto));

/** Where the page keeps the rows an operation's grid shows on a line. */
export const claveDeGrilla = (linea, operacion) => `${linea.id}|${operacion.id}`;

/**
 * The products left without an amount on the per-unit invoice lines, which get no discount, by their codes. `grillas`
 * are the rows each grid shows (`claveDeGrilla`): only they know the items of a later invoice.
 */
export const productosSinMonto = (lineas, grillas = {}) =>
  lineas.filter(sinMontoPropio).flatMap((l) => l.facturas.flatMap((f) => vaciosDe(f.lista, grillas[claveDeGrilla(l, f)])));

/** A total amount split among the line's products: any scope but an invoice (whose split is what was invoiced). */
export const repartePorCriterio = (linea) => linea.modo === 'monto_total' && linea.alcance !== 'factura';

/** An amount as the design writes it: "$ 850.000" in pesos, "USD 19.800" in dollars, rounded to units. */
export const dinero = (moneda, n) => `${moneda === 'ARS' ? '$' : 'USD'} ${Math.round(n).toLocaleString('es-AR')}`;

export const nuevaLinea = (marca = '') => ({
  id: ++siguienteId,
  alcance: 'productos',
  productos: [],
  facturas: [],
  marca,
  categoria: '',
  monto: '',
  modo: 'por_unidad',
  topeUnidades: '',
  topeMonto: '',
  compartido: false,
  reparto: '',
  // The scope of the stored sell in lump sum an edit loaded this line from (`alcanceDeLinea`), or null.
  totalGuardado: null,
  // A per-unit invoice line an edit loaded with an amount of its own keeps asking for it (`pideMonto`).
  montoGuardado: false,
});

const PRODUCTOS_A_NOMBRAR = 2;

/** What a line covers, as the cap summary names it: its products' codes, its brand, category or invoices. */
function alcanceDe(linea) {
  if (linea.alcance === 'marca') return linea.marca;
  if (linea.alcance === 'categoria') return linea.categoria;
  const nombres = linea.alcance === 'factura' ? linea.facturas.map((f) => f.numero) : linea.productos.map((p) => p.codigo);
  const resto = nombres.length - PRODUCTOS_A_NOMBRAR;
  const vistos = nombres.slice(0, resto > 1 ? PRODUCTOS_A_NOMBRAR : nombres.length).join(', ');
  return resto > 1 ? `${vistos} y ${resto} más` : vistos;
}

/**
 * Every line's cap for the summary under the stores (tactical sell in USD S9, owner: "solo pone en la leyenda la
 * primer línea de abajo no todas"): "Línea N · <scope>" with its unit cap and/or money cap, or "sin tope".
 */
export function topesDeLineas(lineas, moneda) {
  return lineas.map((linea, i) => {
    const unidades = numeroDe(linea.topeUnidades);
    const monto = numeroDe(linea.topeMonto);
    const topes = [
      unidades != null && unidades > 0 ? `${unidades.toLocaleString('es-AR')} u.` : null,
      monto != null && monto > 0 ? dinero(moneda, monto) : null,
    ].filter(Boolean);
    const alcance = alcanceDe(linea);
    const label = alcance ? `Línea ${i + 1} · ${alcance}` : `Línea ${i + 1}`;
    return { label, valor: topes.join(' o ') || 'sin tope' };
  });
}

// A copy is a new line: a stored lump sum pairs with one line only.
export const copiarLinea = (linea) => ({
  ...linea,
  id: ++siguienteId,
  totalGuardado: null,
  productos: [...linea.productos],
  facturas: [...linea.facturas],
});

/** An es-AR amount as typed ("3,6", "1.500", "850000") -> its number, or null when empty or not a number. */
export function numeroDe(texto) {
  const limpio = String(texto ?? '').trim().replace(/\s/g, '').replace(/\./g, '').replace(',', '.');
  if (limpio === '') return null;
  const n = Number(limpio);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

/** A whole number as typed, or null. */
const enteroDe = (texto) => {
  const n = numeroDe(texto);
  return n == null ? null : Math.floor(n);
};

/**
 * An operation's invoice pick after checking or unchecking one invoice (varias facturas S3): from all invoices
 * (`null`) to that one, and back to all when the last one is unchecked, so an empty pick never goes out.
 */
export function alternarFactura(facturasCt, ct) {
  if (!facturasCt?.length) return [ct];
  const resto = facturasCt.filter((c) => c !== ct);
  if (resto.length === facturasCt.length) return [...facturasCt, ct];
  return resto.length ? resto : null;
}

/** Several products may share one cap; one product, a brand, a category or an invoice cannot. */
export const puedeCompartir = (linea) => linea.alcance === 'productos' && linea.productos.length > 1;
export const esCompartida = (linea) => puedeCompartir(linea) && linea.compartido;

/** How many times a line's caps count: once per product when each product has its own caps, else once. */
export const vecesDelTope = (linea) =>
  linea.alcance === 'productos' && !esCompartida(linea) ? Math.max(1, linea.productos.length) : 1;

/**
 * The units a line can reach at most (its unit cap, per product when the caps are), or 0 without a unit cap; a total
 * amount split by criterion has none.
 */
export const unidadesDelTope = (linea) =>
  repartePorCriterio(linea) ? 0 : (enteroDe(linea.topeUnidades) || 0) * vecesDelTope(linea);

/**
 * The most a line can charge, as the design computes it: a total amount is itself; a percentage only its money cap;
 * an amount per unit times its unit cap (per product, times the products), never above the money cap.
 */
export function maximoACobrar(linea, contadores = 1) {
  const monto = montoDe(linea);
  const topeU = enteroDe(linea.topeUnidades);
  const topeM = numeroDe(linea.topeMonto);
  if (linea.modo === 'monto_total') return monto; // a total is split once, never per store
  const porContador = (valor) => (valor == null ? valor : valor * contadores);
  if (linea.modo === 'porcentaje') return porContador(topeM);
  if (!monto || !topeU) return porContador(topeM);
  const porUnidades = monto * topeU * vecesDelTope(linea);
  return porContador(topeM != null ? Math.min(porUnidades, topeM) : porUnidades);
}

/** What all the lines can charge at most together; `contadores` caps per line (`contadoresDelTope`). */
export const maximoTotal = (lineas, contadores = 1) =>
  lineas.reduce((total, linea) => total + (maximoACobrar(linea, contadores) || 0), 0);

/** The scope and amount kinds a type offers: invoices are sell in only; both offer a total amount on every scope. */
export const alcancesDe = (tipo) =>
  tipo === 'sell_in' ? ['productos', 'marca', 'categoria', 'factura'] : ['productos', 'marca', 'categoria'];
export const modosDe = () => ['por_unidad', 'porcentaje', 'monto_total'];

/**
 * Whether a sell in total amount over products, a brand or a category cannot go in this currency: the backend takes
 * it in ARS, or in USD converted at the tactical's fixed rate (S4). The invoice total line keeps its own rules.
 */
const totalSinTipoDeCambio = (tipo, alcance, moneda, tcModo) =>
  tipo === 'sell_in' && alcance !== 'factura' && moneda === 'USD' && tcModo !== 'fijo';

/** Why a sell in total amount in USD is off, in the backend's words. */
export const TOTAL_USD_SIN_TC_FIJO = 'Un monto total en USD necesita tipo de cambio fijo.';

/** The backend's words for a new sell in lump sum (`bonos_crud.MONTO_TOTAL_RETIRADO`, sell-in-costo-si T5 PR A, L25). */
export const MONTO_TOTAL_RETIRADO =
  'Un bono de sell in por monto total no se puede cargar por ahora: si es sobre las ventas, cargalo como sell out';

/**
 * What a line targets, compared the way the backend pairs an edited line with a stored one (`tacticals._mismo_alcance`):
 * the scope and, by scope, the brand and category, the category, or the set of products.
 */
export const alcanceDeLinea = (linea) =>
  JSON.stringify([
    linea.alcance,
    linea.alcance === 'marca' ? linea.marca : '',
    linea.alcance === 'marca' || linea.alcance === 'categoria' ? linea.categoria || '' : '',
    linea.alcance === 'productos' ? linea.productos.map((p) => p.item_id).sort((a, b) => a - b) : [],
  ]);

/**
 * Whether a sell in line over products, a brand or a category cannot be a total amount (T5 PR A, L25): only a stored
 * lump sum an edit loaded, still on the same scope, stays one. An invoice line keeps its total.
 */
export const totalRetirado = (tipo, linea) =>
  tipo === 'sell_in' && linea.alcance !== 'factura' && linea.totalGuardado !== alcanceDeLinea(linea);

/** The amount kinds a line shows but cannot use: a sell in total amount in USD without a fixed rate (S4). */
export const modosNoDisponibles = (tipo, alcance, moneda, tcModo) =>
  totalSinTipoDeCambio(tipo, alcance, moneda, tcModo) ? ['monto_total'] : [];

/**
 * A line with another amount kind: a total amount split by criterion takes no caps (S1), so they are cleared, and
 * the criterion goes when it stops being one.
 */
export function conModo(linea, modo) {
  const cambiada = { ...linea, modo };
  if (repartePorCriterio(cambiada)) return { ...cambiada, topeUnidades: '', topeMonto: '', compartido: false };
  return { ...cambiada, reparto: '' };
}

/**
 * A line moved to another scope, as the design does: an invoice is charged as a total amount, and leaving it goes
 * back to per unit; a sell out total amount keeps its kind across products, brand and category.
 */
export function conAlcance(linea, alcance) {
  let { modo } = linea;
  // A brand line's category narrows that brand (SISO S3): it means something else on any other scope.
  if ((alcance === 'marca') !== (linea.alcance === 'marca')) linea = { ...linea, categoria: '' };
  if (alcance === 'factura') modo = 'monto_total';
  else if (linea.alcance === 'factura') modo = 'por_unidad';
  return conModo({ ...linea, alcance, montoGuardado: false }, modo);
}

/**
 * The lines a type keeps when the user switches to it: sell out has no invoices; sell in keeps every line (a total
 * amount split by criterion included, S4).
 */
export function lineasPara(tipo, lineas) {
  return lineas.map((linea) => {
    if (tipo === 'sell_in') return linea;
    return linea.alcance === 'factura' ? { ...conAlcance(linea, 'productos'), facturas: [] } : linea;
  });
}

const cuantas = (n, singular, plural) => `${n} ${n === 1 ? singular : plural}`;

/**
 * Every line of a sell in tactical is an invoice line (factura sin fecha S2c): it has no dates, each invoice applies
 * until its units are sold, and the server fills the header from the invoices.
 */
export const porFactura = (form, lineas) =>
  form.tipo === 'sell_in' && lineas.length > 0 && lineas.every((l) => l.alcance === 'factura');

/** What stops a save, the first thing only, in the design's words; null when it can be sent. */
export function problemaDe(form, lineas) {
  if (!form.nombre.trim()) return 'Poné un nombre para el tactical antes de crearlo.';
  if (!form.marcas?.length) return 'Elegí la marca del tactical.';
  if (!porFactura(form, lineas)) {
    if (!form.fechaDesde || !form.fechaHasta) return 'Completá la vigencia del tactical.';
    if (form.fechaDesde > form.fechaHasta) return 'La fecha desde no puede ser posterior a la fecha hasta.';
  }
  if (form.moneda === 'USD' && form.tcModo === 'fijo' && !(numeroDe(form.tipoCambio) > 0)) {
    return 'Completá el tipo de cambio fijo.';
  }
  if (form.tipo === 'sell_out' && mlSinTienda(form.todasTiendas !== false, form.tiendaKeys ?? ALCANCE_INICIAL.tiendaKeys)) {
    return 'Mercado Libre está tildado sin ninguna tienda: tildá Todas las tiendas oficiales o al menos una tienda.';
  }
  if (!lineas.length) return 'Agregá al menos una línea antes de crear el tactical.';
  const faltan = (falta, que) => {
    const n = lineas.filter(falta).length;
    return n ? `Hay ${cuantas(n, 'línea', 'líneas')} sin ${que}. ${n === 1 ? 'Completala o eliminala' : 'Completalas o eliminalas'}.` : null;
  };
  // A cap exists to bound the money: one typed but unreadable must stop the save, never go out as "no cap".
  const mal = (falla, que, arreglo) => {
    const n = lineas.filter(falla).length;
    return n ? `Hay ${cuantas(n, 'línea', 'líneas')} con ${que}. ${n === 1 ? 'Corregila' : 'Corregilas'}${arreglo}.` : null;
  };
  const retiradas = (n) => (n ? `${MONTO_TOTAL_RETIRADO}. Cambiá ${n === 1 ? 'la línea' : 'las líneas'} a por unidad o %.` : null);
  const ilegible = (texto) => String(texto ?? '').trim() !== '' && numeroDe(texto) == null;
  return (
    faltan((l) => l.alcance === 'productos' && !l.productos.length, 'productos') ||
    faltan((l) => l.alcance === 'factura' && !l.facturas.length, 'factura') ||
    faltan((l) => l.alcance === 'marca' && !l.marca, 'marca') ||
    faltan((l) => l.alcance === 'categoria' && !l.categoria, 'categoría') ||
    faltan((l) => !sinMontoPropio(l) && !(numeroDe(l.monto) > 0), 'monto') ||
    faltan(sinNingunMonto, 'ningún producto con monto') ||
    retiradas(lineas.filter((l) => l.modo === 'monto_total' && totalRetirado(form.tipo, l)).length) ||
    faltan((l) => repartePorCriterio(l) && !l.reparto, 'reparto del monto total') ||
    mal(
      (l) => repartePorCriterio(l) && totalSinTipoDeCambio(form.tipo, l.alcance, form.moneda, form.tcModo),
      'un monto total en USD sin tipo de cambio fijo',
      ' o elegí tipo de cambio fijo',
    ) ||
    mal((l) => l.modo === 'porcentaje' && numeroDe(l.monto) > 100, 'un porcentaje mayor a 100', '') ||
    mal((l) => conGrilla(l) && l.facturas.some((f) => listaConProblema(f.lista)), 'ítems o grupos sin un valor válido', '') ||
    mal((l) => ilegible(l.topeUnidades) || ilegible(l.topeMonto), 'un tope que no es un número', ' o borrá el tope') ||
    mal((l) => numeroDe(l.topeUnidades) != null && !Number.isInteger(numeroDe(l.topeUnidades)), 'un tope de unidades que no es entero', '') ||
    null
  );
}

/** A per-unit invoice line with an operation where no product has an amount: there is nothing to save. */
const sinNingunMonto = (linea) => sinMontoPropio(linea) && linea.facturas.some((f) => !tieneAlgunMonto(f.lista));

const ilegibleTope = (texto) => String(texto ?? '').trim() !== '' && numeroDe(texto) == null;

/**
 * Form fields that would stop a save (header card). Keys match what Nuevo paints as incomplete after a failed attempt.
 */
export function faltantesDeForm(form, lineas) {
  const faltan = [];
  if (!form.nombre.trim()) faltan.push('nombre');
  if (!form.marcas?.length) faltan.push('marcas');
  if (!porFactura(form, lineas)) {
    if (!form.fechaDesde || !form.fechaHasta || form.fechaDesde > form.fechaHasta) faltan.push('vigencia');
  }
  if (form.moneda === 'USD' && form.tcModo === 'fijo' && !(numeroDe(form.tipoCambio) > 0)) faltan.push('tipoCambio');
  if (form.tipo === 'sell_out' && mlSinTienda(form.todasTiendas !== false, form.tiendaKeys ?? ALCANCE_INICIAL.tiendaKeys)) {
    faltan.push('tiendas');
  }
  return faltan;
}

function topesQueFaltan(linea) {
  const unidades = numeroDe(linea.topeUnidades);
  const mal =
    ilegibleTope(linea.topeUnidades) || ilegibleTope(linea.topeMonto) || (unidades != null && !Number.isInteger(unidades));
  return mal ? ['tope'] : [];
}

/**
 * Line fields that would stop a save for that row alone. Keys: incluye | monto | reparto | tope.
 */
export function faltantesDeLinea(form, linea) {
  const faltan = [];
  if (linea.alcance === 'productos' && !linea.productos.length) faltan.push('incluye');
  if (linea.alcance === 'factura' && !linea.facturas.length) faltan.push('incluye');
  if (linea.alcance === 'marca' && !linea.marca) faltan.push('incluye');
  if (linea.alcance === 'categoria' && !linea.categoria) faltan.push('incluye');
  if (conGrilla(linea) && linea.facturas.some((f) => listaConProblema(f.lista))) faltan.push('incluye');
  if (sinNingunMonto(linea) && !faltan.includes('incluye')) faltan.push('incluye');
  if (sinMontoPropio(linea)) return [...faltan, ...topesQueFaltan(linea)];
  if (!(numeroDe(linea.monto) > 0)) faltan.push('monto');
  else if (linea.modo === 'porcentaje' && numeroDe(linea.monto) > 100) faltan.push('monto');
  if (linea.modo === 'monto_total' && totalRetirado(form.tipo, linea)) faltan.push('monto');
  if (repartePorCriterio(linea) && !linea.reparto) faltan.push('reparto');
  if (repartePorCriterio(linea) && totalSinTipoDeCambio(form.tipo, linea.alcance, form.moneda, form.tcModo)) {
    faltan.push('monto');
  }
  return [...faltan, ...topesQueFaltan(linea)];
}

/** A brand line's scope: its brand, and the category it narrows to when one is chosen (SISO S3). */
const deMarca = (linea) => ({
  alcance: 'marca',
  marca: linea.marca,
  ...(linea.categoria ? { categoria: linea.categoria } : {}),
});

/** One line of the contract; an invoice line becomes one per chosen invoice. */
function lineasDelContrato(linea) {
  // A total amount split by criterion has no caps (S1): it sends its criterion instead, and no tope_por_producto.
  if (repartePorCriterio(linea)) {
    const total = { modo_monto: 'monto_total', valor: numeroDe(linea.monto), tope_unidades: null, tope_monto: null };
    const criterio = { reparto_criterio: linea.reparto };
    if (linea.alcance === 'productos') {
      return [{ alcance: 'productos', item_ids: linea.productos.map((p) => p.item_id), ...total, ...criterio }];
    }
    if (linea.alcance === 'marca') return [{ ...deMarca(linea), ...total, ...criterio }];
    return [{ alcance: 'categoria', categoria: linea.categoria, ...total, ...criterio }];
  }
  const comun = {
    modo_monto: linea.modo,
    valor: montoDe(linea),
    tope_unidades: enteroDe(linea.topeUnidades),
    tope_monto: numeroDe(linea.topeMonto),
  };
  // `tope_por_producto` goes on products lines only (Contrato final); one invoice per contract line.
  if (linea.alcance === 'productos') {
    const item_ids = linea.productos.map((p) => p.item_id);
    return [{ alcance: 'productos', item_ids, ...comun, tope_por_producto: !esCompartida(linea) }];
  }
  if (linea.alcance === 'marca') return [{ ...deMarca(linea), ...comun }];
  if (linea.alcance === 'categoria') return [{ alcance: 'categoria', categoria: linea.categoria, ...comun }];
  // No `facturas_ct` is every invoice of the operation, also those linked later; a pick sends its CT ids.
  return linea.facturas.map((f) => ({
    alcance: 'factura',
    pedido_compra_id: f.id,
    ...(f.facturasCt?.length ? { facturas_ct: [...f.facturasCt] } : {}),
    ...comun,
    // Its item list (sell in factura items): always both fields on a line with the grid, `[]` clearing it.
    ...(conGrilla(linea) ? listaDelContrato(f.lista) : {}),
  }));
}

/**
 * `{ body, origen }`: the body of `POST /tacticals`, and for each of its lines the screen line it came from
 * (`origen[i]` is the 1-based screen line of the body's line i + 1), so a message naming a body line can name the
 * line the user sees.
 */
export function cuerpoDe(form, lineas, gruposTiendas = [], alcancePorTienda = ALCANCE_POR_TIENDA) {
  const usd = form.moneda === 'USD';
  const body = {
    tipo: form.tipo,
    nombre: form.nombre.trim(),
    marcas: form.marcas,
    referencia: form.referencia.trim() || null,
    // An all-invoice tactical has no dates: the server takes them from its invoices.
    fecha_desde: porFactura(form, lineas) ? null : form.fechaDesde,
    fecha_hasta: porFactura(form, lineas) ? null : form.fechaHasta,
    moneda: form.moneda,
    // ARS sends neither exchange-rate field; `tipo_cambio` goes only with a fixed rate (Contrato final).
    ...(usd ? { tc_modo: form.tcModo } : {}),
    ...(usd && form.tcModo === 'fijo' ? { tipo_cambio: numeroDe(form.tipoCambio) } : {}),
    incluye_iva: form.incluyeIva,
    acumulable: form.acumulable,
    ...(alcancePorTienda
      ? {
          ...alcanceDelContrato(form.todasTiendas !== false, form.tiendaKeys ?? ALCANCE_INICIAL.tiendaKeys, gruposTiendas),
          tope_compartido: Boolean(form.topeCompartido),
        }
      : {}),
    nota: form.nota.trim() || null,
    lineas: [],
  };
  const origen = [];
  lineas.forEach((linea, index) => {
    lineasDelContrato(linea).forEach((l) => {
      body.lineas.push(l);
      origen.push(index + 1);
    });
  });
  return { body, origen };
}

/** "Línea 3: …" of the body -> "Línea N: …" of the screen; any other message stays as it is. */
export function conLineaDeLaPantalla(mensaje, origen) {
  return mensaje.replace(/^Línea (\d+):/, (todo, n) => (origen[Number(n) - 1] ? `Línea ${origen[Number(n) - 1]}:` : todo));
}
