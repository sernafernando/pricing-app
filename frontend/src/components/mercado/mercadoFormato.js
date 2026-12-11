/**
 * Formatting for the Mercado screen (handoffs/nubimetrics-plan.md PR2): Nubimetrics figures are estimates, so every
 * number keeps its window next to it and none of them is mixed with our own sales.
 */

const ENTERO = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const DECIMAL = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 1 });
const PESOS = new Intl.NumberFormat('es-AR', { style: 'currency', currency: 'ARS', maximumFractionDigits: 0 });

export const DIAS_POR_MES = 30;

export const entero = (n) => (n === null || n === undefined ? '—' : ENTERO.format(n));
export const decimal = (n) => (n === null || n === undefined ? '—' : DECIMAL.format(n));
export const pesos = (n) => (n === null || n === undefined ? '—' : PESOS.format(n));

/** Units per month from units per day; null when unknown. */
export const porMes = (porDia) => (porDia === null || porDia === undefined ? null : porDia * DIAS_POR_MES);

export function rangoPrecios(min, max) {
  if (min === null || min === undefined) return '—';
  return min === max ? pesos(min) : `${pesos(min)} – ${pesos(max)}`;
}

const DIA_MES = new Intl.DateTimeFormat('es-AR', { day: 'numeric', month: 'numeric', timeZone: 'UTC' });

/** "1/11 – 8/12 (38 días)" from ISO dates; null without a window. */
export function ventana(desde, hasta, dias) {
  if (!desde || !hasta) return null;
  const fecha = (iso) => DIA_MES.format(new Date(`${iso}T00:00:00Z`));
  return `${fecha(desde)} – ${fecha(hasta)}${dias ? ` (${dias} días)` : ''}`;
}

const soloDigitos = (valor) => String(valor ?? '').replace(/\D/g, '').replace(/^0+/, '');
const soloLetras = (valor) => String(valor ?? '').toUpperCase().replace(/[^0-9A-Z]/g, '');

/** A product's master (`GET /productos-propios/{id}/maestro`) as `MercadoProducto`'s props. */
export function productoDelMaestro(maestro) {
  return {
    ean: maestro.campos.ean?.valor || maestro.codigo,
    modelo: maestro.campos.codigo_fabricante?.valor,
    nombre: maestro.campos.nombre?.valor,
    marca: maestro.campos.marca_id?.nombre,
    stock: maestro.lectura.stock,
    precioLista: maestro.lectura.precio_lista_ml,
  };
}

/**
 * The market models that are our product: same EAN (leading zeros do not matter, EAN-13 vs UPC) or same model (case,
 * spaces and dashes do not matter). Only gtin/model match, never the title (plan PR4).
 */
export function modelosDelProducto(modelos, { ean, modelo } = {}) {
  const nuestroEan = soloDigitos(ean);
  const nuestroModelo = soloLetras(modelo);
  if (!nuestroEan && !nuestroModelo) return [];
  return (modelos || []).filter(
    (m) =>
      (nuestroModelo && soloLetras(m.modelo) === nuestroModelo) ||
      (nuestroEan && (m.gtins || []).some((g) => soloDigitos(g) === nuestroEan)),
  );
}

/** Readable text from one message: a string, or FastAPI's validation list ([{msg, loc}, ...]). */
function texto(valor) {
  if (typeof valor === 'string') return valor.trim() || null;
  if (Array.isArray(valor)) {
    const partes = valor.map((d) => (typeof d === 'string' ? d : d?.msg)).filter((m) => typeof m === 'string' && m);
    return partes.length ? partes.join('; ') : null;
  }
  return null;
}

/** The API's own message ({error: {message}} or {detail}) as text, or null; never an object to render. */
export function mensajeDeError(error) {
  const data = error?.response?.data;
  return texto(data?.error?.message) || texto(data?.detail) || null;
}

const PORCENTAJE = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 1 });

/** A growth as a fraction (0.12) → "+12 %", "−4 %" (true minus sign), "—" when unknown. */
export function crecimiento(fraccion) {
  if (fraccion === null || fraccion === undefined) return '—';
  const valor = PORCENTAJE.format(Math.abs(fraccion * 100));
  if (fraccion > 0) return `+${valor} %`;
  return fraccion < 0 ? `−${valor} %` : `${valor} %`;
}

/** A share as a fraction (0.054) → "5,4 %". */
export const participacion = (fraccion) => (fraccion === null || fraccion === undefined ? '—' : `${PORCENTAJE.format(fraccion * 100)} %`);

const MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];

/** "2026-11" → "noviembre de 2026". */
export function mesLargo(mes) {
  const [anio, m] = (mes || '').split('-').map(Number);
  return anio && m ? `${MESES[m - 1]} de ${anio}` : mes || '';
}

/** The `n` months up to `mes` (included), newest first: "2026-11", "2026-10", … */
export function mesesHasta(mes, n) {
  const [anio, m] = mes.split('-').map(Number);
  return Array.from({ length: n }, (_, i) => {
    const d = new Date(anio, m - 1 - i, 1);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  });
}
