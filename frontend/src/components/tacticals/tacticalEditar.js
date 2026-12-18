import { numeroDe } from '../tactical/tacticalLineas';
import { alcanceDe, montosDeLinea, vacio } from './tacticalsFormat';

/**
 * The Editar dialog (tacticals F1): only the name, the note, the end date and each POSTed line's caps change; lines,
 * values and scope do not (that is Anular + Renovar). The detail has one entry per child, grouped back by `linea`.
 */

const texto = (v) => (vacio(v) ? '' : String(Number(v)).replace('.', ','));

function tituloDe(hijos) {
  const [primero] = hijos;
  if (primero.alcance !== 'productos') return alcanceDe(primero).titulo;
  const productos = hijos.reduce((n, h) => n + (h.productos ?? []).length, 0);
  const nombre = productos === 1 ? '1 producto' : `${productos} productos`;
  if (hijos.length > 1) return `${nombre}, cada uno con su tope`;
  return productos > 1 ? `${nombre} con un tope compartido` : nombre;
}

/**
 * The most any child of a line used, per currency it used (`montos_usados`, sell in incident S1: a % cost line over
 * USD and ARS products used one amount in each, never added).
 */
function usadosDe(hijos) {
  const maximos = new Map();
  for (const { moneda, monto } of hijos.flatMap(montosDeLinea)) {
    maximos.set(moneda, Math.max(maximos.get(moneda) ?? 0, Number(monto ?? 0)));
  }
  return [...maximos.entries()].map(([moneda, monto]) => ({ moneda, monto }));
}

function lineasDe(tactical) {
  const porLinea = new Map();
  for (const hijo of tactical.lineas) porLinea.set(hijo.linea, [...(porLinea.get(hijo.linea) ?? []), hijo]);
  return [...porLinea.entries()].sort(([a], [b]) => a - b);
}

/** The dialog's starting values: the caps a line has and the most any of its children already used. */
export function valoresDeEdicion(tactical) {
  return {
    nombre: tactical.nombre,
    nota: tactical.nota ?? '',
    fechaHasta: tactical.fecha_hasta,
    lineas: lineasDe(tactical).map(([linea, hijos]) => ({
      linea,
      titulo: tituloDe(hijos),
      topeUnidades: vacio(hijos[0].tope_unidades) ? '' : String(hijos[0].tope_unidades),
      topeMonto: texto(hijos[0].tope_monto),
      usadas: Math.max(...hijos.map((h) => Number(h.unidades_usadas ?? 0))),
      usados: usadosDe(hijos),
      // A cap is typed and stored in the tactical's currency (`tope_monto` of the PATCH; a cost bonus's own currency
      // follows it, `moneda_de_costo`), never in the currency a % line's used amount reads in (sell in incident S1).
      monedaTope: tactical.moneda,
      admiteTopes: hijos[0].modo_monto !== 'monto_total',
    })),
  };
}

/** What the form cannot send: the server judges the rest (dates against today, caps against what was used). */
export function problemaDeEdicion(valores, porFactura = false) {
  if (!valores.nombre.trim()) return 'El nombre no puede quedar vacío.';
  // An all-invoice tactical has no end date (factura sin fecha S4): the dialog does not show it.
  if (!porFactura && !valores.fechaHasta) return 'Elegí la fecha hasta.';
  for (const l of valores.lineas) {
    const unidades = numeroDe(l.topeUnidades);
    if (l.topeUnidades.trim() && (unidades == null || !Number.isInteger(unidades))) {
      return `La línea ${l.linea} tiene un tope de unidades que no es un número entero.`;
    }
    if (l.topeMonto.trim() && numeroDe(l.topeMonto) == null) {
      return `La línea ${l.linea} tiene un tope de monto que no es un número.`;
    }
  }
  return null;
}

/** The PATCH body: only what changed; an emptied cap goes as null, which removes it. */
export function cuerpoDeEdicion(tactical, valores) {
  const antes = valoresDeEdicion(tactical);
  const cuerpo = {};
  const nombre = valores.nombre.trim();
  if (nombre !== antes.nombre) cuerpo.nombre = nombre;
  const nota = valores.nota.trim() || null;
  if (nota !== (tactical.nota ?? null)) cuerpo.nota = nota;
  if (valores.fechaHasta !== antes.fechaHasta) cuerpo.fecha_hasta = valores.fechaHasta;
  const lineas = [];
  for (const l of valores.lineas) {
    const previa = antes.lineas.find((a) => a.linea === l.linea);
    const cambio = { linea: l.linea };
    const unidades = numeroDe(l.topeUnidades);
    if (unidades !== numeroDe(previa.topeUnidades)) cambio.tope_unidades = unidades;
    const monto = numeroDe(l.topeMonto);
    if (monto !== numeroDe(previa.topeMonto)) cambio.tope_monto = monto;
    if (Object.keys(cambio).length > 1) lineas.push(cambio);
  }
  if (lineas.length) cuerpo.lineas = lineas;
  return cuerpo;
}

/**
 * A collected tactical edited in the full form (owner 18/12): its money stays until the collection is undone, so only
 * the safe fields go, as the PATCH body. `antes` and `despues` are the full form's PUT bodies (`cuerpoDe`) as loaded
 * and as saved; their lines are the tactical's lines in order (line N is `lineas[N - 1]`). Null when anything else
 * changed (values, lines, scope, dates other than the end date).
 */
export function cambiosSeguros(antes, despues) {
  const sin = (objeto, claves) => Object.fromEntries(Object.entries(objeto).filter(([clave]) => !claves.includes(clave)));
  const seguros = (cuerpo) => ({
    resto: sin(cuerpo, ['nombre', 'nota', 'fecha_hasta', 'lineas']),
    lineas: cuerpo.lineas.map((linea) => sin(linea, ['tope_unidades', 'tope_monto'])),
  });
  const a = seguros(antes);
  const d = seguros(despues);
  if (JSON.stringify(a) !== JSON.stringify(d)) return null;
  const cuerpo = {};
  if (despues.nombre !== antes.nombre) cuerpo.nombre = despues.nombre;
  if (despues.nota !== antes.nota) cuerpo.nota = despues.nota;
  if (despues.fecha_hasta !== antes.fecha_hasta) cuerpo.fecha_hasta = despues.fecha_hasta;
  const lineas = [];
  despues.lineas.forEach((linea, index) => {
    const previa = antes.lineas[index];
    const cambio = { linea: index + 1 };
    if (linea.tope_unidades !== previa.tope_unidades) cambio.tope_unidades = linea.tope_unidades;
    if (linea.tope_monto !== previa.tope_monto) cambio.tope_monto = linea.tope_monto;
    if (Object.keys(cambio).length > 1) lineas.push(cambio);
  });
  if (lineas.length) cuerpo.lineas = lineas;
  return cuerpo;
}
