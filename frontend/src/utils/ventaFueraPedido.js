import { formatPrecioInput, parsePrecioInput } from './precioInput';

/** The sale entry's lines and figures. Amounts are added in whole cents, and rounded half up like the backend, so the
 * total on screen is the one that is saved, and the one Odoo invoices (`_totales` in ventas_fuera_pedidos.py). */

const centavos = (valor) => Math.round(Number(valor) * 100);

let ultimaClave = 0;

/** A line of the form: what the operator types stays as text. `producto`: as `GET .../productos` gives it. */
export function nuevaLinea(producto, { cantidad = 1, precio = '' } = {}) {
  ultimaClave += 1;
  return { clave: ultimaClave, producto, cantidad: String(cantidad), precio };
}

export const cantidadDe = (linea) => {
  const texto = linea.cantidad.trim();
  const valor = /^\d{1,5}$/.test(texto) ? Number(texto) : 0;
  return valor >= 1 ? valor : null;
};

/** The price in use, with Odoo's two decimals: more of them ("82,644628") are rounded before multiplying. */
export const precioDe = (linea) => {
  const texto = linea.precio.trim();
  const [, corto, tercero] = /^([^,]*,\d{2})(\d)\d*$/.exec(texto) ?? [null, texto, '0'];
  const valor = parsePrecioInput(corto);
  if (valor === null) return null;
  const redondeado = (centavos(valor) + (tercero >= '5' ? 1 : 0)) / 100;
  return redondeado > 0 ? redondeado : null;
};

/** What is wrong with a line, or null. */
export function problemaDe(linea) {
  if (linea.producto.motivo) return linea.producto.motivo;
  if (cantidadDe(linea) === null) return 'Cantidad: un número entero desde 1';
  if (precioDe(linea) === null) return linea.precio.trim() ? 'Precio: por ejemplo 1.234,50' : 'Falta el precio';
  return null;
}

/** The line's amount without IVA, null while it is incomplete. */
export function subtotalDe(linea) {
  const cantidad = cantidadDe(linea);
  const precio = precioDe(linea);
  return cantidad === null || precio === null ? null : (cantidad * centavos(precio)) / 100;
}

/** `{neto, iva: [{tasa, importe}], total}` of the complete lines. */
export function totalesDe(lineas) {
  const bases = new Map();
  for (const linea of lineas) {
    const subtotal = subtotalDe(linea);
    if (subtotal !== null) {
      const tasa = Number(linea.producto.iva);
      bases.set(tasa, (bases.get(tasa) ?? 0) + centavos(subtotal));
    }
  }
  const neto = [...bases.values()].reduce((suma, base) => suma + base, 0);
  const iva = [...bases]
    .sort(([a], [b]) => a - b)
    .map(([tasa, base]) => ({ tasa, importe: Math.round((base * centavos(tasa)) / 10000) }));
  const total = iva.reduce((suma, { importe }) => suma + importe, neto);
  return { neto: neto / 100, iva: iva.map((i) => ({ ...i, importe: i.importe / 100 })), total: total / 100 };
}

/** `10,5 %` */
export const porcentaje = (tasa) => (tasa === null ? '—' : `${String(Number(tasa)).replace('.', ',')} %`);

export const comoPrecio = (valor) => formatPrecioInput(valor === null ? null : Number(valor));

/** The body of `POST` / `PUT`; the money goes as text. */
export function cuerpoDe({ cliente, vendedor, lineas }) {
  return {
    pricing_cust_id: cliente.cust_id,
    sm_id: vendedor,
    lineas: lineas.map((linea) => ({
      item_id: linea.producto.item_id,
      cantidad: cantidadDe(linea),
      precio_neto: precioDe(linea).toFixed(2),
    })),
  };
}

export const ESTADOS = {
  borrador: { texto: 'Borrador', tono: 'neutral' },
  confirmado: { texto: 'Confirmada', tono: 'info' },
  anulado: { texto: 'Anulada', tono: 'danger' },
};
