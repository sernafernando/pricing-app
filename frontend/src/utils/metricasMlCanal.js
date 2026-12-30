/**
 * The Métricas board's channel (vpf-metricas-canal-fe S5, S6, C3, C4): Mercado Libre, the ventas por fuera of the
 * GBP PDF, or both. The backend enforces every rule here; the screen only offers what it would accept.
 */

export const CANALES = ['ml', 'fuera', 'todo'];
export const DEFAULT_CANAL = 'ml';
export const CANAL_OPTIONS = [
  { value: 'ml', label: 'ML' },
  { value: 'fuera', label: 'Por fuera' },
  { value: 'todo', label: 'Todo' },
];

// The cost of the fuera lines: Costo D (Precio Costo x (1 + the dated Costo D % of Admin → Constantes Pricing), the default) or the plain Precio Costo.
export const COSTOS = ['costo_d', 'costo'];
export const DEFAULT_COSTO = 'costo_d';
export const COSTO_OPTIONS = [
  { value: 'costo_d', label: 'Costo D' },
  { value: 'costo', label: 'Costo' },
];
export const COSTO_LABELS = { costo_d: 'Costo D', costo: 'Costo' };

// The `rows[].canal` of canal=todo, as the Canal column reads it.
export const ROW_CANAL_LABELS = { ml: 'ML', fuera: 'Por fuera', ambos: 'ML + fuera' };

const VER_ML = 'ml_metricas.ver';
const VER_FUERA = 'ventas_fuera.ver_metricas_pdf';
// The old ML dashboard's permissions (vpf-pdf-metricas L26 A): /dashboard-metricas-ml redirects to canal=ml, so its
// viewers keep ML metrics, and with its own "ganancia" too they keep what it showed: the base margin (Total Gauss and
// markup), never the rest of the profit view. The backend applies the same rule (`_margen_base`).
const VER_DASHBOARD = 'ventas_ml.ver_dashboard';
const GANANCIA_DASHBOARD = 'ventas_ml.ver_ganancia';

/** Whether the viewer may read the ML channel: `ml_metricas.ver` or the old dashboard's `ventas_ml.ver_dashboard`. */
export const puedeVerMl = (tienePermiso) => tienePermiso(VER_ML) || tienePermiso(VER_DASHBOARD);

/** The channels a viewer may use, in the selector's order (S5): `tplink.solo` keeps ML only (403 elsewhere). */
export function canalesPermitidos(tienePermiso, { tpSolo = false } = {}) {
  const ml = puedeVerMl(tienePermiso);
  const fuera = !tpSolo && tienePermiso(VER_FUERA);
  return [ml && 'ml', fuera && 'fuera', ml && fuera && 'todo'].filter(Boolean);
}

/** `requested` when the viewer may use it; otherwise the first channel it may (a PDF-only viewer: Por fuera). */
export function canalInicial(requested, permitidos) {
  if (permitidos.includes(requested)) return requested;
  return permitidos[0] ?? DEFAULT_CANAL;
}

// Por fuera's figures, each by its own permission (metricas-vendedor-scope S3): the board columns, sorts and KPI cards
// of each. The backend blanks them and refuses their sorts; the page drops them.
const FIGURAS_FUERA = {
  'ventas_fuera.ver_costo': ['costo', 'costo_canal', 'costo_si', 'tp_cost_unit', 'tp_cost_period'],
  'ventas_fuera.ver_ganancia': [
    'total_gauss',
    'total_tp',
    'ads_cost',
    'ads',
    'sell_out',
    'total_gauss_sell',
    'total_gauss_cupones',
    'cupones',
  ],
  'ventas_fuera.ver_markup': ['markup', 'markup_delta', 'markup_trend', 'markup_range', 'markup_sell', 'markup_cupones'],
};

/** The column, sort and KPI ids of the Por fuera figures the user lacks, on fuera and todo (none on ML). */
export function figurasOcultas(canal, tienePermiso) {
  if (canal === 'ml') return new Set();
  return new Set(Object.entries(FIGURAS_FUERA).flatMap(([codigo, ids]) => (tienePermiso(codigo) ? [] : ids)));
}

// The coupon campaigns are Mercado Libre's only (owner 30/12): the columns, sorts and KPI card Por fuera never has.
const CUPONES_ML = ['cupones', 'total_gauss_cupones', 'markup_cupones'];

/** Every column, sort and KPI id the board leaves out on `canal`: the figures the user lacks (`figurasOcultas`) and the
 * coupons on Por fuera. A saved sort or column by one of them is dropped like any hidden figure. */
export function ocultasDelTablero(canal, tienePermiso) {
  return new Set([...figurasOcultas(canal, tienePermiso), ...(canal === 'fuera' ? CUPONES_ML : [])]);
}

/** The profit view of a channel (S6): each side needs its own profit permission; Por fuera's is any of its three
 * figures (S3), the ones it lacks hidden by `figurasOcultas`. */
export function margenPermitido(canal, tienePermiso) {
  const ml = tienePermiso('ml_metricas.ver_ganancia');
  const fuera = Object.keys(FIGURAS_FUERA).some((codigo) => tienePermiso(codigo));
  if (canal === 'fuera') return fuera;
  if (canal === 'todo') return ml && fuera;
  return ml;
}

/**
 * Total Gauss and markup of a channel: the profit view, or -- canal=ml only -- the old dashboard's pair
 * `ventas_ml.ver_dashboard` + `ventas_ml.ver_ganancia` (no TP costs, ads, sell out nor margin sorts).
 */
export function margenBasePermitido(canal, tienePermiso) {
  if (margenPermitido(canal, tienePermiso)) return true;
  return canal === 'ml' && tienePermiso(VER_DASHBOARD) && tienePermiso(GANANCIA_DASHBOARD);
}

const capitalize = (text) => (text ? text.charAt(0).toUpperCase() + text.slice(1).toLowerCase() : '');
const INT_FORMAT = new Intl.NumberFormat('es-AR');

/** `kpis.fuera.por_tipo` as one line: "104 Fc A · 54 Fc B · 6 Nc A". */
export function formatPorTipo(porTipo) {
  return (porTipo ?? []).map(({ tipo, letra, cantidad }) => `${INT_FORMAT.format(cantidad)} ${capitalize(tipo)} ${letra}`).join(' · ');
}

const two = (n) => String(n).padStart(2, '0');

/** When a PDF was uploaded, as "16/11 12:10" (local time); null when unknown. */
export function formatPdfStamp(value) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return `${two(date.getDate())}/${two(date.getMonth() + 1)} ${two(date.getHours())}:${two(date.getMinutes())}`;
}

/** A "sin producto" row: a fuera line whose code is no product of the catalog (negative product id, C3). */
export const isSinProducto = (row) => Number(row?.product_item_id) < 0;
