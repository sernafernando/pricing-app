import { formatMarkupInput, formatPrecioInput, parseMarkupInput, parsePrecioInput } from './precioInput';

/** The sale entry's lines. What a price is worth in the other ways, and every total, come from the server
 * (`POST .../calcular`), which is the one that saves and invoices: nothing is added up here. */

export const CON_IVA = 'con_iva';
export const SIN_IVA = 'sin_iva';
export const MARKUP = 'markup';

/** The ways of typing a price; `campo`: the figure of a calculated line that shows it. */
export const VISTAS = [
  { value: CON_IVA, label: 'Con IVA', nombre: 'Precio con IVA', campo: 'precio_con_iva' },
  { value: SIN_IVA, label: 'Sin IVA', nombre: 'Precio sin IVA', campo: 'precio_neto' },
  { value: MARKUP, label: 'Markup %', nombre: 'Markup %', campo: 'markup' },
];

let ultimaClave = 0;

/**
 * A line of the form. Its price is `texto`, as typed in the way `modo` says, or one that came from the server: exact in
 * `valor` (the order's price or markup spread over the lines), or the saved line's (`lineaId`), with its cost of then.
 * `envio`: only of the shipping's line (`LineaEnvio`).
 */
export function nuevaLinea(producto, datos = {}) {
  ultimaClave += 1;
  return {
    clave: ultimaClave,
    producto,
    cantidad: '1',
    modo: null,
    texto: '',
    valor: null,
    lineaId: null,
    fijo: false,
    delPedido: null,
    envio: null,
    ...datos,
  };
}

/** The change of a line whose price is now this text. */
export const precioEscrito = (modo, texto) => ({ modo, texto, valor: null, lineaId: null, delPedido: null });

export const comoTexto = (modo, valor) => {
  const numero = valor === null || valor === undefined ? null : Number(valor);
  return modo === MARKUP ? formatMarkupInput(numero) : formatPrecioInput(numero);
};

/** `texto` as the API takes it ("1234.50"), or null when it is not a price or markup that can be used. */
export function aValor(modo, texto) {
  const valor = modo === MARKUP ? parseMarkupInput(texto) : parsePrecioInput(texto);
  if (valor === null || (modo === MARKUP ? valor <= -100 || valor > 100000 : valor <= 0)) return null;
  return valor.toFixed(2);
}

export const ejemploDe = (modo) =>
  modo === MARKUP ? 'Markup: por ejemplo 25 o -3,5' : 'Precio: por ejemplo 1.234,50';

const valorDe = (linea) => linea.valor ?? (linea.modo === null ? null : aValor(linea.modo, linea.texto));

export const cantidadDe = (linea) => {
  const texto = linea.cantidad.trim();
  const valor = /^\d{1,5}$/.test(texto) ? Number(texto) : 0;
  return valor >= 1 ? valor : null;
};

export const tienePrecio = (linea) => linea.lineaId !== null || valorDe(linea) !== null;

/** What is wrong with a line, or null. */
export function problemaDe(linea) {
  if (linea.envio) {
    const { precio, bonificado } = linea.envio;
    return !bonificado && precio !== null && aValor(CON_IVA, precio) === null ? ejemploDe(CON_IVA) : null;
  }
  if (linea.producto.motivo) return linea.producto.motivo;
  if (cantidadDe(linea) === null) return 'Cantidad: un número entero desde 1';
  if (!tienePrecio(linea)) return linea.texto.trim() ? ejemploDe(linea.modo) : 'Falta el precio';
  return null;
}

/** The line as the API takes it, or null while it cannot be sent. Without a price it is sent too: what the product has
 * (whether its markup can be used) does not depend on it. */
export function cuerpoDeLinea(linea) {
  if (linea.envio) return problemaDe(linea) ? null : cuerpoDelEnvio(linea);
  const cantidad = cantidadDe(linea);
  if (linea.producto.motivo || cantidad === null) return null;
  const comun = { item_id: linea.producto.item_id, cantidad, fijo: linea.fijo };
  if (linea.lineaId !== null) return { ...comun, linea_id: linea.lineaId };
  const valor = valorDe(linea);
  return valor === null ? comun : { ...comun, modo: linea.modo, valor };
}

const cuerpoDelEnvio = ({ producto, lineaId, envio: { precio, bonificado } }) => ({
  item_id: producto.item_id,
  cantidad: 1,
  linea_id: lineaId,
  shipping: { price: precio === null ? null : aValor(CON_IVA, precio), waived: bonificado },
});

/** The shipping's part of a saved line, as the form holds it. */
export const envioDeLinea = (shipping) => ({
  precio: shipping.price_by_hand ? comoTexto(CON_IVA, shipping.price) : null,
  bonificado: shipping.waived,
  guardado: shipping,
});

/** With one more product. The shipping stays at the end, as the server saves it. */
export const conProducto = (lineas, linea) => [...lineas.filter((l) => !l.envio), linea, ...lineas.filter((l) => l.envio)];

/**
 * The change for a new quantity. An amount given by the order's price was for the quantity of then: the line stays with
 * the unit price it had. It does not wait for the server's figures, which may still be coming.
 */
export function cantidadNueva(linea, cantidad) {
  const modo = { importe_con_iva: CON_IVA, importe_sin_iva: SIN_IVA }[linea.modo];
  // `delPedido`: undoing the order's price would bring back the one of another quantity.
  if (!modo) return { cantidad, delPedido: null };
  return { cantidad, ...precioEscrito(modo, comoTexto(modo, Number(valorDe(linea)) / cantidadDe(linea))) };
}

/** `10,5 %` */
export const porcentaje = (tasa) =>
  tasa === null || tasa === undefined ? '—' : `${String(Number(tasa)).replace('.', ',')} %`;

