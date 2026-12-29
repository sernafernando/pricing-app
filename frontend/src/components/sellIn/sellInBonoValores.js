/**
 * Form values of a bonus and the API body built from them (`SellInBonoIn`).
 *
 * A bonus reaches a brand, a category, some models or one Compras operation (`alcance`) and pays an
 * amount per invoiced unit or a % of the invoiced net (`tipo`); the body carries only the fields of its
 * scope and kind, since the backend refuses the others. A cost bonus (`base`) is instead a % in ARS of each sale's
 * cost, by sale date, for old operations without their invoice loaded, or an ARS total split across its products by a
 * criterion (`monto_total`, tactical monto total S4: no caps, no model values).
 */

import { REPARTOS } from '../tactical/tacticalLineas';

export const BASE_FACTURA = 'factura';
export const BASE_COSTO = 'costo_venta';

/** Whether the values (or a bonus as the API answered it) are a bonus over the sale's cost. */
export const esBonoCosto = (bono) => bono.base === BASE_COSTO;

export const MONTO_TOTAL = 'monto_total';

/** Whether the values (or a bonus as the API answered it) are a total amount split across the products (S4). */
export const esMontoTotal = (bono) => bono.tipo === MONTO_TOTAL;

/** How a total is split, as sell out names it: equal parts, by units sold, by cost. */
export const CRITERIOS = REPARTOS;

/** The stored criterion as the screen names it. */
export const nombreDeCriterio = (criterio) => CRITERIOS.find((c) => c.value === criterio)?.label ?? '—';

export const BONO_VACIO = {
  alcance: 'marca',
  marca: '',
  categoria: '',
  // A brand bonus's category (SISO S3): loaded from a tactical, shown and kept on an edit, never offered here.
  categoriaDeMarca: '',
  // [{ itemId, label, montoUnit, porcentaje }]: a model's own value of each kind, '' when it uses the bonus's.
  // Both are kept so switching the kind back restores them; only the bonus's kind is sent.
  modelos: [],
  pedido: null, // { id, numero }
  tipo: 'por_unidad',
  montoUnit: '',
  // A stored per-unit invoice bonus with no amount of its own: its products carry it (loaded in its tactical).
  montoPorProducto: false,
  porcentaje: '',
  // A `monto_total` bonus: its ARS total as typed and how it is split ('' until chosen).
  montoTotal: '',
  reparto: '',
  moneda: 'USD',
  fechaDesde: '',
  fechaHasta: '',
  descripcion: '',
  // One cap shared by every product and purchase of the bonus (T24): invoiced units and/or money in its currency;
  // '' is no cap.
  topeUnidades: '',
  topeMonto: '',
  // The money cap as stored, with its currency (null on a new bonus): the form brings it back when the currency
  // returns to it. Never sent.
  topeGuardado: null,
  // What the bonus is a % of (API: T25d; form: T25e): the invoiced net ('factura') or the cost of each sale ('costo_venta', for old
  // operations without their invoice loaded). Set on create only: the backend refuses a change on edit.
  base: BASE_FACTURA,
  // Only on a cost bonus: the loaded % includes IVA and is divided by each product's IVA rate (S33).
  incluyeIva: false,
  // The invoice bonus's kind, currency, scope and money cap before moving to the cost base, brought back when returning to it.
  // Never sent.
  antesDeCosto: null,
  // Whether it adds to the other bonuses on the same unit (T27, sell out's meaning): unticked, it pays only on units no
  // earlier bonus paid, and a later bonus does not pay on its units either.
  acumulable: true,
};

/** The label of a model chip: code and description, or the bare item when the catalog lost it. */
export const etiquetaModelo = (modelo) => (modelo.codigo ? `${modelo.codigo} · ${modelo.descripcion}` : `Item ${modelo.item_id}`);

const texto = (value) => (value != null ? String(Number(value)) : '');

/** Whether the amount is each product's: only while the bonus stays a per-unit invoice one. */
export const esPorProducto = (v) => Boolean(v.montoPorProducto) && v.alcance === 'factura' && v.tipo === 'por_unidad';

/** The form values of a bonus as the API answered it. */
export const valoresDeBono = (bono) => ({
  alcance: bono.alcance ?? 'marca',
  marca: bono.marca ?? '',
  categoria: bono.categoria ?? '',
  categoriaDeMarca: bono.alcance === 'marca' ? (bono.categoria ?? '') : '',
  modelos: (bono.modelos ?? []).map((m) => ({ itemId: m.item_id, label: etiquetaModelo(m), montoUnit: texto(m.monto_unit), porcentaje: texto(m.porcentaje) })),
  pedido: bono.pedido_id ? { id: bono.pedido_id, numero: bono.pedido_numero ?? String(bono.pedido_id) } : null,
  tipo: bono.tipo ?? 'por_unidad',
  montoUnit: texto(bono.monto_unit),
  montoPorProducto: bono.alcance === 'factura' && bono.tipo === 'por_unidad' && bono.monto_unit == null,
  porcentaje: texto(bono.porcentaje),
  montoTotal: texto(bono.monto_total),
  reparto: bono.reparto_criterio ?? '',
  moneda: bono.moneda,
  fechaDesde: bono.fecha_desde,
  fechaHasta: bono.fecha_hasta,
  descripcion: bono.descripcion ?? '',
  topeUnidades: bono.tope_unidades != null ? String(bono.tope_unidades) : '',
  topeMonto: texto(bono.tope_monto),
  topeGuardado: { moneda: bono.moneda, monto: texto(bono.tope_monto) },
  base: bono.base ?? BASE_FACTURA,
  incluyeIva: Boolean(bono.incluye_iva),
  antesDeCosto: null,
  acumulable: bono.acumulable ?? true,
});

/** The key of the bonus's kind in the API and in a model's form values. */
const CAMPO_DEL_TIPO = { por_unidad: ['monto_unit', 'montoUnit'], porcentaje: ['porcentaje', 'porcentaje'] };

/** A model's own value of the bonus's kind, trimmed; '' when it uses the bonus's (a total takes none). */
export const valorDeModelo = (modelo, tipo) => (CAMPO_DEL_TIPO[tipo] ? String(modelo[CAMPO_DEL_TIPO[tipo][1]] ?? '').trim() : '');

/**
 * The models with a value the body leaves out (the backend refuses them): of the other kind, or any value on a total.
 */
export const modelosConOtroTipo = (v) => {
  const tiene = (m, tipo) => valorDeModelo(m, tipo) !== '';
  if (esMontoTotal(v)) return v.modelos.filter((m) => tiene(m, 'por_unidad') || tiene(m, 'porcentaje'));
  return v.modelos.filter((m) => tiene(m, v.tipo === 'porcentaje' ? 'por_unidad' : 'porcentaje'));
};

/** A model as an object (authoritative on the backend): its value of the bonus's kind, none to use the bonus's. */
const modeloDelBody = (modelo, tipo) => {
  if (!CAMPO_DEL_TIPO[tipo]) return { item_id: modelo.itemId };
  const valor = valorDeModelo(modelo, tipo);
  return valor === '' ? { item_id: modelo.itemId } : { item_id: modelo.itemId, [CAMPO_DEL_TIPO[tipo][0]]: valor };
};

const CAMPO_DEL_ALCANCE = {
  marca: (v) => ({ marca: v.marca, ...(v.categoriaDeMarca ? { categoria: v.categoriaDeMarca } : {}) }),
  categoria: (v) => ({ categoria: v.categoria }),
  modelos: (v) => ({ modelos: v.modelos.map((m) => modeloDelBody(m, v.tipo)) }),
  factura: (v) => ({ pedido_id: v.pedido?.id ?? null }),
};

/**
 * The values after a currency change: the money cap is in the bonus's currency, so moving to another one empties it
 * (to be entered again there), and coming back to the stored currency brings the stored cap back, so a round trip
 * never drops it.
 */
export const conMoneda = (valores, moneda) => {
  if (moneda === valores.moneda) return valores;
  const guardado = valores.topeGuardado;
  return { ...valores, moneda, topeMonto: guardado && guardado.moneda === moneda ? guardado.monto : '' };
};

/**
 * The values after a base change. The cost base is always a % in ARS over a brand, a category or some models (the
 * backend refuses the rest), so moving to it forces those and leaves an invoice scope for a brand; coming back to the
 * invoice base restores the kind, currency and scope it had.
 */
export const conBase = (valores, base) => {
  if (base === valores.base) return valores;
  if (base === BASE_COSTO) {
    // The money cap too: moving to ARS empties a cap typed in another currency, and the round trip must not drop it.
    const antesDeCosto = { tipo: valores.tipo, moneda: valores.moneda, alcance: valores.alcance, topeMonto: valores.topeMonto };
    const enPesos = conMoneda(valores, 'ARS');
    return { ...enPesos, base, tipo: 'porcentaje', alcance: valores.alcance === 'factura' ? 'marca' : valores.alcance, antesDeCosto };
  }
  const previo = valores.antesDeCosto;
  if (!previo) return { ...valores, base, incluyeIva: false };
  // Back in the same currency (ARS), the cap typed meanwhile stays; back in another one, the saved cap returns.
  const topeMonto = previo.moneda === valores.moneda ? valores.topeMonto : previo.topeMonto;
  return { ...valores, base, tipo: previo.tipo, moneda: previo.moneda, alcance: previo.alcance, topeMonto, incluyeIva: false, antesDeCosto: null };
};

/** A cap field as sent: trimmed, or null when empty (empty means no cap). */
const normalizarTope = (valor) => String(valor ?? '').trim() || null;

/**
 * The base fields of the body: none on an invoice bonus (the backend's default, so its body is as before); a cost
 * bonus sends its base on create only (it never changes) and its IVA flag on create and edit.
 */
const camposDeBase = (valores, nuevo) => {
  if (!esBonoCosto(valores)) return {};
  return nuevo ? { base: BASE_COSTO, incluye_iva: valores.incluyeIva } : { incluye_iva: valores.incluyeIva };
};

/**
 * The create/edit body (`SellInBonoIn`): a full replace on edit; an empty cap is sent as null (no cap). `nuevo`: true
 * only on a create, the only time the base is sent; it defaults to an edit so a caller that leaves it out never sends
 * a base the backend refuses to change.
 */
/** The amount fields of the body: the bonus's kind's only (a total sends its total and its criterion). */
const camposDelMonto = (valores) => {
  if (esMontoTotal(valores)) return { monto_total: valores.montoTotal.trim(), reparto_criterio: valores.reparto };
  return valores.tipo === 'porcentaje' ? { porcentaje: valores.porcentaje } : { monto_unit: esPorProducto(valores) ? null : valores.montoUnit };
};

export const bodyDeBono = (valores, nuevo = false) => {
  // A total has no caps (the total is its cap): null clears any stored one, as the backend requires.
  const total = esMontoTotal(valores);
  return {
    alcance: valores.alcance,
    ...CAMPO_DEL_ALCANCE[valores.alcance](valores),
    tipo: valores.tipo,
    ...camposDelMonto(valores),
    moneda: valores.moneda,
    fecha_desde: valores.fechaDesde,
    fecha_hasta: valores.fechaHasta,
    descripcion: valores.descripcion.trim() || null,
    tope_unidades: total ? null : normalizarTope(valores.topeUnidades),
    tope_monto: total ? null : normalizarTope(valores.topeMonto),
    acumulable: valores.acumulable,
    ...camposDeBase(valores, nuevo),
  };
};

const ALCANCE_COMPLETO = {
  marca: (v) => Boolean(v.marca),
  categoria: (v) => Boolean(v.categoria),
  modelos: (v) => v.modelos.length > 0,
  factura: (v) => Boolean(v.pedido),
};

/**
 * Whether the form has everything a bonus needs; the backend still validates the rest (a total of zero or less goes
 * to it, so its own message shows).
 */
export const bonoCompleto = (v) => {
  const monto = esMontoTotal(v)
    ? String(v.montoTotal ?? '').trim() !== '' && Boolean(v.reparto)
    : v.tipo === 'porcentaje'
      ? Number(v.porcentaje) > 0
      : esPorProducto(v) || Number(v.montoUnit) > 0;
  return ALCANCE_COMPLETO[v.alcance](v) && monto && Boolean(v.fechaDesde && v.fechaHasta);
};

/** Why a model's own value cannot be saved (zero or less, a percentage over 100), or null. */
export const errorDeModelos = (v) => {
  if (v.alcance !== 'modelos' || esMontoTotal(v)) return null;
  const porcentaje = v.tipo === 'porcentaje';
  for (const modelo of v.modelos) {
    const valor = valorDeModelo(modelo, v.tipo);
    if (valor === '') continue;
    if (!(Number(valor) > 0)) return `El ${porcentaje ? 'porcentaje' : 'monto por unidad'} de ${modelo.label} debe ser mayor que cero.`;
    if (porcentaje && Number(valor) > 100) return `El porcentaje de ${modelo.label} no puede superar 100.`;
  }
  return null;
};

/**
 * Why the shared cap cannot be saved, or null: units must be plain digits above zero, money a plain decimal above
 * zero with up to 2 decimals (the backend's NUMERIC(18, 2) refuses more instead of rounding). Plain notation only:
 * "1e3" is refused here rather than by the backend.
 */
export const errorDeTope = (v) => {
  if (esMontoTotal(v)) return null; // a total sends no caps
  const unidades = normalizarTope(v.topeUnidades);
  if (unidades !== null && !(/^\d+$/.test(unidades) && Number(unidades) > 0)) return 'El tope de unidades debe ser un número entero mayor que cero.';
  const monto = normalizarTope(v.topeMonto);
  if (monto !== null && !/^\d+(\.\d+)?$/.test(monto)) return 'El tope de monto debe ser un número mayor que cero.';
  if (monto !== null && !(Number(monto) > 0)) return 'El tope de monto debe ser mayor que cero.';
  if (monto !== null && !/^\d+(\.\d{1,2})?$/.test(monto)) return 'El tope de monto admite hasta 2 decimales.';
  return null;
};

/** What is left of the bonus's cap ("20 u de 100 · USD 500,00 de USD 3.000,00"), or null without a cap. */
export const restanteDeTope = (bono, formatEntero, formatMonto) => {
  const partes = [];
  if (bono.tope_unidades != null) partes.push(`${formatEntero(bono.tope_unidades_restantes)} u de ${formatEntero(bono.tope_unidades)}`);
  if (bono.tope_monto != null) partes.push(`${formatMonto(bono.tope_monto_restante, bono.moneda)} de ${formatMonto(bono.tope_monto, bono.moneda)}`);
  return partes.length ? partes.join(' · ') : null;
};

const FALTA_ALCANCE = { marca: 'marca', categoria: 'categoría', modelos: 'al menos un modelo', factura: 'pedido de compra' };

/** What the operator must fill, for the "Faltan datos" message. */
const FALTA_MONTO = { porcentaje: 'porcentaje', por_unidad: 'monto por unidad', monto_total: 'monto total, cómo repartirlo' };

export const faltanDatos = (v) =>
  `Faltan datos: ${FALTA_ALCANCE[v.alcance]}, ${FALTA_MONTO[v.tipo] ?? FALTA_MONTO.por_unidad} y fechas de ${esBonoCosto(v) ? 'venta' : 'factura'}.`;

/** "Migrado del offset #9" for a bonus created from a legacy offset, or null. */
export const origenDeBono = (bono) => (bono.offset_origen_id != null ? `Migrado del offset #${bono.offset_origen_id}` : null);

/** What the bonus reaches, in a few words: "Marca TP-LINK", "Categoría Switches", "2 modelos", "Factura N° P-00042". */
export const alcanceDeBono = (bono) => {
  switch (bono.alcance) {
    case 'categoria':
      return `Categoría ${bono.categoria}`;
    case 'modelos':
      return bono.modelos.length === 1 ? '1 modelo' : `${bono.modelos.length} modelos`;
    case 'factura':
      return bono.pedido_id ? `Factura N° ${bono.pedido_numero ?? bono.pedido_id}` : 'Factura (operación borrada)';
    default:
      return bono.categoria ? `Marca ${bono.marca} · ${bono.categoria}` : `Marca ${bono.marca}`;
  }
};
