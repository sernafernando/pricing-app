/**
 * The item list of a tactical's invoice line (sell in factura items, design §3): its groups and each item's value,
 * the actions of the items grid, the preview of what the invoice gives, and the `grupos` / `items` of the contract
 * (`TacticalLineaIn`, saved into the line's bonus by `bonos_crud`). Pure functions, no React.
 *
 * A list is `{ grupos, items }`, kept on each operation of the line (`linea.facturas[i].lista`):
 * - `grupos`: `[{ nombre, tipo: 'porcentaje' | 'por_unidad' | 'monto_total', valor (text as typed), reparto }]`;
 * - `items`: `{ [item_id]: { tipo, valor, grupo, cuota } }`, `tipo` one of `linea` (the line's value, "resto de la
 *   factura"), `porcentaje` / `por_unidad` (its own value, "propio"), `grupo` (a member of `grupo`) or `sin` ("Sin
 *   descuento"); `cuota` the share of an `iguales` / `costo` group total the backend fixed when it was saved
 *   (`bonos_crud.fijar_cuotas`), dropped as soon as that group or its members change (the save fixes them again).
 *
 * An empty `items` is no list: the line reaches its whole invoice with its value, as before. With items the line
 * reaches ONLY them: an invoiced item without a row gets nothing and is flagged "Ítem nuevo sin cargar" (owner L3, Q4
 * "opción 2") until someone gives it a value, a group, "Usar el de la línea" or "Sin descuento". The first action on an
 * operation without a list writes every row of the grid, each with the line's value, then applies itself.
 *
 * On a per-unit line with no amount of its own (`sinMontoPropio`, owner 2026-12-29) a `linea` item is an empty one: it
 * gets no discount, and the screen names it before saving. Each item keeps its `codigo` for that.
 */

import { REPARTOS, montoDe, numeroDe, sinMontoPropio } from './tacticalLineas';

export const LISTA_VACIA = { grupos: [], items: {} };

/**
 * On an invoice a total is split by its invoiced units, not by the units sold (design §3). A function: this module and
 * `tacticalLineas` import each other, so `REPARTOS` is read when called, never while the modules load.
 */
export const repartosFactura = () =>
  REPARTOS.map((r) => (r.value === 'unidades' ? { ...r, label: 'Según unidades facturadas' } : r));

export const tieneLista = (lista) => Object.keys(lista?.items ?? {}).length > 0;

/** A stored list (`TacticalLineaOut.grupos` / `.items`) as the screen keeps it. */
export function listaDeGuardada(grupos = [], items = []) {
  const texto = (valor) => (valor == null ? '' : String(Number(valor)).replace('.', ','));
  const deItem = (i) => {
    if (i.sin_descuento) return { tipo: 'sin' };
    if (i.grupo) return { tipo: 'grupo', grupo: i.grupo, cuota: i.cuota ?? null };
    if (i.porcentaje != null) return { tipo: 'porcentaje', valor: texto(i.porcentaje) };
    if (i.monto_unit != null) return { tipo: 'por_unidad', valor: texto(i.monto_unit) };
    return { tipo: 'linea' };
  };
  return {
    grupos: grupos.map((g) => ({ nombre: g.nombre, tipo: g.tipo, valor: texto(g.valor), reparto: g.reparto_criterio ?? '' })),
    items: Object.fromEntries(items.map((i) => [i.item_id, { ...deItem(i), codigo: i.codigo ?? undefined }])),
  };
}

/** Whether some item has an amount, its own or its group's. */
export const tieneAlgunMonto = (lista) => Object.values(lista?.items ?? {}).some((v) => v.tipo !== 'linea' && v.tipo !== 'sin');

/**
 * The items left empty, by code: the rows the grid shows empty, one of a later invoice ("sin cargar") too, or the
 * list's own while the grid (`{ filas, facturado }`) is not loaded.
 */
export const vaciosDe = (lista, grilla) =>
  grilla
    ? grilla.filas.filter((f) => ['linea', 'sin_cargar'].includes(estadoDe(lista, f, grilla.facturado).tipo)).map((f) => f.codigo)
    : Object.entries(lista?.items ?? {})
        .filter(([, v]) => v.tipo === 'linea')
        .map(([id, v]) => v.codigo ?? `Ítem ${id}`);

/**
 * The contract's `grupos` / `items` of a list, both always sent for a line that shows the grid: a full edit that
 * leaves them out keeps the stored list (`tacticals._con_listas_guardadas`), so `[]` is how a list is cleared.
 */
export function listaDelContrato(lista) {
  if (!tieneLista(lista)) return { grupos: [], items: [] };
  const items = Object.entries(lista.items).map(([id, v]) => {
    const item_id = Number(id);
    if (v.tipo === 'porcentaje') return { item_id, porcentaje: numeroDe(v.valor) };
    if (v.tipo === 'por_unidad') return { item_id, monto_unit: numeroDe(v.valor) };
    if (v.tipo === 'grupo') return { item_id, grupo: v.grupo };
    if (v.tipo === 'sin') return { item_id, sin_descuento: true };
    return { item_id };
  });
  const grupos = lista.grupos.map((g) => ({
    nombre: g.nombre,
    tipo: g.tipo,
    valor: numeroDe(g.valor),
    reparto_criterio: g.tipo === 'monto_total' ? g.reparto || null : null,
  }));
  return { grupos, items };
}

/** A value of an item or a group that the backend would refuse: empty, zero, unreadable, or a % above 100. */
const valorMalo = (tipo, valor) => {
  const n = numeroDe(valor);
  return !(n > 0) || (tipo === 'porcentaje' && n > 100);
};

/** Whether a list holds a value the save would refuse (a group's total also needs its criterion). */
export function listaConProblema(lista) {
  if (!tieneLista(lista)) return false;
  return (
    lista.grupos.some((g) => valorMalo(g.tipo, g.valor) || (g.tipo === 'monto_total' && !g.reparto)) ||
    Object.values(lista.items).some((v) => (v.tipo === 'porcentaje' || v.tipo === 'por_unidad') && valorMalo(v.tipo, v.valor))
  );
}

/** Groups left without items go: the backend refuses an empty group. */
function sinGruposVacios(lista) {
  const usados = new Set(Object.values(lista.items).filter((v) => v.tipo === 'grupo').map((v) => v.grupo));
  return { ...lista, grupos: lista.grupos.filter((g) => usados.has(g.nombre)) };
}

/** The first action on an operation without a list writes every row of the grid with the line's value. */
function sembrada(lista, filas) {
  if (tieneLista(lista)) return lista;
  return { grupos: [...(lista?.grupos ?? [])], items: Object.fromEntries(filas.map((f) => [f.item_id, { tipo: 'linea', codigo: f.codigo }])) };
}

/** The fixed shares of these groups go: they no longer hold (the save fixes them again). */
function sinCuotas(lista, nombres) {
  const items = Object.fromEntries(
    Object.entries(lista.items).map(([id, v]) => [id, v.tipo === 'grupo' && nombres.has(v.grupo) ? { ...v, cuota: null } : v]),
  );
  return { ...lista, items };
}

function conValor(lista, filas, ids, valor) {
  const base = sembrada(lista, filas);
  const tocados = new Set(ids.map((id) => base.items[id]?.grupo).filter(Boolean));
  if (valor.grupo) tocados.add(valor.grupo);
  const items = { ...base.items };
  ids.forEach((id) => {
    items[id] = { ...valor, codigo: filas.find((f) => f.item_id === id)?.codigo ?? items[id]?.codigo };
  });
  return sinGruposVacios(sinCuotas({ ...base, items }, tocados));
}

/** "Agrupar…": the ticked items become a new group with its own value (and criterion, for a total). */
export function agrupar(lista, filas, ids, grupo) {
  const base = sembrada(lista, filas);
  const nombre = grupo.nombre.trim();
  return conValor({ ...base, grupos: [...base.grupos, { ...grupo, nombre }] }, filas, ids, { tipo: 'grupo', grupo: nombre });
}

/** "Poner valor…": the ticked items get their own value ("propio"), out of any group. */
export const ponerValor = (lista, filas, ids, tipo, valor) => conValor(lista, filas, ids, { tipo, valor });
/** "Sin descuento". */
export const sinDescuento = (lista, filas, ids) => conValor(lista, filas, ids, { tipo: 'sin' });
/** "Usar el de la línea": the item takes the line's value (its row stays, so it is no longer "sin cargar"). */
export const usarLinea = (lista, filas, ids) => conValor(lista, filas, ids, { tipo: 'linea' });

/** An amount typed on a row of a per-unit line with none of its own; clearing it leaves the item empty. */
export const escribirMonto = (lista, filas, id, valor) =>
  valor.trim() === '' ? usarLinea(lista, filas, [id]) : ponerValor(lista, filas, [id], 'por_unidad', valor);

export const cambiarGrupo = (lista, nombre, cambios) =>
  sinCuotas(
    { ...lista, grupos: lista.grupos.map((g) => (g.nombre === nombre ? { ...g, ...cambios } : g)) },
    new Set([nombre]),
  );

export const cambiarValorItem = (lista, itemId, valor) => ({
  ...lista,
  items: { ...lista.items, [itemId]: { ...lista.items[itemId], valor } },
});

/** Why a new group cannot be created, or null. */
export function problemaDelGrupo(lista, { nombre, tipo, valor, reparto }) {
  if (!nombre.trim()) return 'Poné un nombre para el grupo.';
  if ((lista?.grupos ?? []).some((g) => g.nombre === nombre.trim())) return 'Ya hay un grupo con ese nombre.';
  if (valorMalo(tipo, valor)) return tipo === 'porcentaje' ? 'Poné un porcentaje mayor que cero y hasta 100.' : 'Poné un valor mayor que cero.';
  if (tipo === 'monto_total' && !reparto) return 'Elegí cómo repartir el monto total.';
  return null;
}

export function problemaDelValor(tipo, valor) {
  if (!valorMalo(tipo, valor)) return null;
  return tipo === 'porcentaje' ? 'Poné un porcentaje mayor que cero y hasta 100.' : 'Poné un valor mayor que cero.';
}

/** What an item is in the grid: its value kind, or `sin_cargar` (invoiced, no row in an existing list). */
export function estadoDe(lista, fila, facturado) {
  const v = lista?.items?.[fila.item_id];
  if (v) return v;
  if (fila.sin_cargar || (facturado && tieneLista(lista))) return { tipo: 'sin_cargar' };
  return { tipo: 'linea' };
}

const redondear = (n) => Math.round((n + Number.EPSILON) * 100) / 100;

/** An amount from one currency to another at `tc` (ARS per USD); null when it cannot be converted. */
function convertir(monto, de, a, tc) {
  if (de === a || !a || !de) return monto;
  if (!(tc > 0)) return null;
  return de === 'USD' ? monto * tc : monto / tc;
}

/**
 * A group's total split among its invoiced items, like the worker (`bonos._repartidor`): equal parts, by invoiced
 * units, or by cost (converted to the total's currency at the latest BNA rate); cents half up, the remainder on the
 * heaviest item.
 */
export function repartir(total, filas, criterio, moneda, tasaBna) {
  const pesos = filas.map((f) => {
    if (criterio === 'unidades') return f.cantidad;
    if (criterio === 'costo') {
      const costo = convertir(Number(f.costo ?? 0), f.moneda_costo, moneda, tasaBna);
      return costo == null ? null : Math.max(0, costo);
    }
    return 1;
  });
  if (pesos.includes(null)) return null;
  const suma = pesos.reduce((a, b) => a + b, 0);
  if (!(suma > 0)) return Object.fromEntries(filas.map((f) => [f.item_id, 0]));
  const montos = pesos.map((p) => redondear((total * p) / suma));
  const resto = redondear(total - montos.reduce((a, b) => a + b, 0));
  if (resto) {
    const i = pesos.indexOf(Math.max(...pesos));
    montos[i] = redondear(montos[i] + resto);
  }
  return Object.fromEntries(filas.map((f, i) => [f.item_id, montos[i]]));
}

/**
 * "Total sell in de la factura (neto sin IVA)", computed here with the worker's rules (a preview only; the worker
 * stays the source): each invoiced item paid by its own kind (% of its net; an amount per unit times its units; its
 * share of its group's total: the share fixed when it was saved, else split here), in the invoice's currency (amounts per unit and totals are in the tactical's currency
 * and convert at the operation's rate, `tc`); "Sin descuento" and "sin cargar" items get nothing; the line's caps
 * (units, then money in the tactical's currency) bound the % and per-unit items in grid order, never a group's total.
 *
 * What cannot be computed is never shown as 0 (#2431 verify A1): an amount that needs the operation's rate (or a
 * cost split the BNA rate) without it reads `SIN_TIPO_DE_CAMBIO`, a % of an item without its net `SIN_NETO`, and the
 * total is then left out (`falta` names why). The save is not refused for it: the worker computes it once they exist.
 *
 * Returns `{ porItem, porGrupo, total, porcentaje, moneda, falta }`, or null while nothing is invoiced.
 */
export const SIN_TIPO_DE_CAMBIO = 'sin tipo de cambio';
export const SIN_NETO = 'sin neto';
const pendiente = (m) => typeof m === 'string';

export function previsualizar({ datos, lista, linea, moneda }) {
  if (!datos?.facturado || !datos.items.length) return null;
  const monedaFactura = datos.moneda;
  const tc = Number(datos.tipo_cambio);
  const valorLinea = montoDe(linea);
  const grupos = Object.fromEntries((lista?.grupos ?? []).map((g) => [g.nombre, g]));
  const porItem = {};
  const deGrupoTotal = {};
  let restanUnidades = numeroDe(linea.topeUnidades);
  const topeMonto = numeroDe(linea.topeMonto);
  let restaMonto = topeMonto != null ? convertir(topeMonto, moneda, monedaFactura, tc) : null;
  // A money cap that cannot convert bounds nothing we can show: the capped items wait for the rate.
  const topeSinTasa = topeMonto != null && restaMonto == null;

  const pagar = (fila, tipo, valor) => {
    if (valor == null) return 0;
    let unidades = fila.cantidad;
    if (restanUnidades != null) {
      unidades = Math.max(0, Math.min(unidades, restanUnidades));
      restanUnidades -= unidades;
    }
    const parte = fila.cantidad ? unidades / fila.cantidad : 0;
    if (tipo === 'porcentaje' && fila.neto == null) return SIN_NETO;
    let monto =
      tipo === 'porcentaje'
        ? (Number(fila.neto) * valor * parte) / 100
        : convertir(valor * unidades, moneda, monedaFactura, tc);
    if (monto == null || topeSinTasa) return SIN_TIPO_DE_CAMBIO;
    if (restaMonto != null) {
      monto = Math.max(0, Math.min(monto, restaMonto));
      restaMonto -= monto;
    }
    return redondear(monto);
  };

  datos.items.forEach((fila) => {
    const estado = estadoDe(lista, fila, true);
    if (estado.tipo === 'sin' || estado.tipo === 'sin_cargar') {
      porItem[fila.item_id] = null;
    } else if (estado.tipo === 'grupo') {
      const grupo = grupos[estado.grupo];
      if (grupo?.tipo === 'monto_total') (deGrupoTotal[grupo.nombre] ??= []).push(fila);
      else porItem[fila.item_id] = grupo ? pagar(fila, grupo.tipo, numeroDe(grupo.valor)) : 0;
    } else if (estado.tipo === 'linea') {
      porItem[fila.item_id] = linea.modo === 'monto_total' ? 0 : pagar(fila, linea.modo, valorLinea);
    } else {
      porItem[fila.item_id] = pagar(fila, estado.tipo, numeroDe(estado.valor));
    }
  });
  Object.entries(deGrupoTotal).forEach(([nombre, filas]) => {
    const grupo = grupos[nombre];
    const total = numeroDe(grupo.valor) ?? 0;
    // `iguales` / `costo` shares are fixed at save (`bonos_crud.fijar_cuotas`): a saved, unchanged group shows them;
    // `unidades` follows the invoiced units, and a new or changed group is split here like the backend will.
    const fijas = grupo.reparto !== 'unidades' && filas.every((f) => lista.items[f.item_id]?.cuota != null);
    const partes = fijas
      ? Object.fromEntries(filas.map((f) => [f.item_id, Number(lista.items[f.item_id].cuota)]))
      : repartir(total, filas, grupo.reparto || 'iguales', moneda, Number(datos.tasa_bna));
    filas.forEach((f) => {
      const monto = partes ? convertir(partes[f.item_id], moneda, monedaFactura, tc) : null;
      porItem[f.item_id] = monto == null ? SIN_TIPO_DE_CAMBIO : redondear(monto);
    });
  });
  const porGrupo = {};
  datos.items.forEach((fila) => {
    const estado = estadoDe(lista, fila, true);
    if (estado.tipo !== 'grupo') return;
    const antes = porGrupo[estado.grupo] ?? 0;
    const monto = porItem[fila.item_id];
    porGrupo[estado.grupo] = pendiente(antes) ? antes : pendiente(monto) ? monto : redondear(antes + (monto ?? 0));
  });
  const montos = Object.values(porItem);
  // The rate first: it is the one that usually arrives later and fixes most of them.
  const falta = [SIN_TIPO_DE_CAMBIO, SIN_NETO].find((razon) => montos.includes(razon)) ?? null;
  const total = falta ? null : redondear(montos.reduce((a, m) => a + (m ?? 0), 0));
  const sinNeto = datos.items.some((f) => f.neto == null);
  const neto = datos.items.reduce((a, f) => a + Number(f.neto ?? 0), 0);
  const porcentaje = total != null && !sinNeto && neto > 0 ? (total * 100) / neto : null;
  return { porItem, porGrupo, total, porcentaje, moneda: monedaFactura, falta };
}

/** "9.600,00" */
export const decimal = (n) =>
  Number(n).toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
/** "USD 1.584,00" / "$ 1.584,00" */
export const dinero2 = (moneda, n) => `${moneda === 'ARS' ? '$' : 'USD'} ${decimal(n)}`;

/** A value as the grid's Descuento column writes it: "7,00 %" or "USD 0,50 por unidad". */
export function textoValor(tipo, valor, moneda) {
  const n = numeroDe(valor);
  if (n == null) return '—';
  return tipo === 'porcentaje' ? `${decimal(n)} %` : `${dinero2(moneda, n)} por unidad`;
}

/** "10 · 2 grupos, 1 propio, 1 sin descuento" (plus the items "sin cargar", and the empty ones, when there are). */
export function resumenDe(lista, filas, facturado, linea = {}) {
  const cuenta = (n, uno, varios) => (n ? `${n} ${n === 1 ? uno : varios}` : null);
  const estados = filas.map((f) => estadoDe(lista, f, facturado).tipo);
  const partes = [
    cuenta(lista?.grupos?.length ?? 0, 'grupo', 'grupos'),
    cuenta(estados.filter((t) => t === 'porcentaje' || t === 'por_unidad').length, 'propio', 'propios'),
    sinMontoPropio(linea) ? cuenta(estados.filter((t) => t === 'linea').length, 'sin monto', 'sin monto') : null,
    cuenta(estados.filter((t) => t === 'sin').length, 'sin descuento', 'sin descuento'),
    cuenta(estados.filter((t) => t === 'sin_cargar').length, 'ítem nuevo sin cargar', 'ítems nuevos sin cargar'),
    cuenta(filas.filter((f) => f.sin_porcentaje).length, 'sin % para costo SI', 'sin % para costo SI'),
  ].filter(Boolean);
  return [String(filas.length), partes.join(', ')].filter(Boolean).join(' · ');
}
