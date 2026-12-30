import { chainHeader } from '../../utils/metricasMlLevels';
import { TP_MARKUP_HINT } from '../../utils/metricasMlTp';
import { COSTO_LABELS } from '../../utils/metricasMlCanal';
import { ivaLabel } from '../../utils/metricasMlIva';
import { COVERAGE_HINT, ROTATION_HINT } from './auditoria/rotationCells';

/** The rotation columns start hidden (metricas-rotacion L1): each shown one costs a read of their own. */
export const ROTACION_OCULTAS = { cobertura: false, rotacion: false };
// The coupon figures (ml-coupon-campaigns S5b) are offered in the picker and presets, hidden until shown.
export const CUPONES_OCULTAS = { total_gauss_cupones: false, markup_cupones: false };
/** Their window, never the board's period: the headers say "30D a hoy", the header and cell tooltips this. */
export const VENTANA_ROTACION = 'Ventas de los últimos 30 días hasta hoy, no del período elegido en el tablero.';
export const VENTANA_ROTACION_CELDA = 'ventas de los últimos 30 días hasta hoy, no del período del tablero';

// The picker's dimensions live with the levels, shared with Publicaciones ML.
export { DIMENSION_OPTIONS } from '../../utils/metricasMlLevels';

/**
 * The Métricas ML board's columns (tablero.html): grouped, each leaf
 * hideable from the ColumnPicker except Producto. Margin columns only exist
 * for a user with `ml_metricas.ver_ganancia` (the backend sends them `null`
 * otherwise, and an all-dash column would just be noise).
 */
export const COLUMN_GROUPS = [
  { id: 'producto', label: 'Producto' },
  { id: 'ventas', label: 'Ventas (unidades)' },
  { id: 'markup', label: 'Markup' },
  { id: 'resultado', label: 'Resultado financiero' },
  { id: 'publicidad', label: 'Publicidad' },
  { id: 'rotacion', label: 'Rotación' },
  { id: 'sellin', label: 'Sell out' },
  { id: 'cupones', label: 'Cupones' },
];

export const MARGIN_COLUMNS = new Set([
  'markup',
  'markup_delta',
  'markup_trend',
  'markup_range',
  'total_gauss',
  // The period cost of canal=fuera|todo (`rows[].costo`, vpf-metricas-canal-fe C5).
  'costo_canal',
  'total_tp',
  // `tplink.solo` only: the TP cost of the row (`rows[].costo_tp`), shown as "Costo".
  'costo_tp',
  'ads_cost',
  'costo',
  // The product's current unit costo SI (L75): cost data, like the period's cost beside it.
  'costo_si',
  // "Costos TP" on (owner 30/12): the product's unit TP cost today and the TP store's part of the period's cost.
  'tp_cost_unit',
  'tp_cost_period',
  'sell_out',
  'total_gauss_sell',
  'markup_sell',
  // ml-coupon-campaigns S5b: Total Gauss plus the coupon campaigns' aportes, and the markup with them.
  'total_gauss_cupones',
  'markup_cupones',
]);

// The column's tooltip: what it is, next to the period's Costo, and the marks its cells may carry.
export const COSTO_SI_HINT = [
  'Costo SI actual del producto, por unidad. Informativo: el Costo es el total congelado de las ventas del período.',
  '«lista»: el producto no tiene costo SI y se muestra su costo de lista.',
  '«sin costo»: el producto no tiene costo SI ni costo de lista.',
].join('\n');

export const TP_COST_UNIT_HINT = [
  'Costo TP actual del producto, por unidad y en la moneda en que está cargado. Informativo: no cambia ningún total.',
  '«lista GBP»: no está en la lista TP y se toma el costo de lista de GBP.',
  '«sin costo TP»: no está en ninguna de las dos.',
].join('\n');
export const TP_COST_PERIOD_HINT =
  'Costo TP total de las ventas del período en la tienda TP-Link: el que usa el markup para esas ventas. Las de otras tiendas usan su costo de siempre.';

function productHeader(groupBy, dimension) {
  if (groupBy === 'publication') return 'Publicación / Producto';
  if (groupBy === 'group') return chainHeader(dimension);
  return 'Detalle / SKU / Marca';
}

// The base margin the old ML dashboard's pair sees (`margenBasePermitido`): shown, never a sort (the backend refuses
// margin sorts without the profit view).
const BASE_MARGIN_COLUMNS = new Set(['markup', 'markup_delta', 'markup_trend', 'markup_range', 'total_gauss']);

/**
 * `margenCompleto`: the whole profit view (default: `canSeeMargin`); without it, only `BASE_MARGIN_COLUMNS`.
 * `tpSolo`: a `tplink.solo` user's board (backend P5b) always carries the TP costs and never a Total Gauss, so
 * Total TP takes its place and the markup is Markup TP.
 */
export function buildBoardColumns({
  canSeeMargin,
  margenCompleto = canSeeMargin,
  periodLabel,
  groupBy,
  dimension,
  adsOn = false,
  tpOn = false,
  tpSolo = false,
  canal = 'ml',
  costo = 'costo_d',
  // Por fuera: whether its Facturado shows the Venta with VAT (metricas-fuera-iva; default without).
  conIva = false,
}) {
  const showTp = tpOn || tpSolo;
  const markupHeader = tpSolo ? 'Markup' : 'Markup act.';
  const columns = [
    { id: 'producto', group: 'producto', header: productHeader(groupBy, dimension), enableHiding: false },
    // Todo mixes ML and fuera rows: each says which it is (`rows[].canal`, vpf-metricas-canal-fe C3).
    ...(canal === 'todo' ? [{ id: 'canal', group: 'producto', header: 'Canal' }] : []),
    // The units sold in the chosen period (the KPI's figure, per row), ahead of the fixed windows.
    { id: 'units', group: 'ventas', header: `Unidades ${periodLabel}` },
    { id: 'units_24h', group: 'ventas', header: '24H' },
    { id: 'units_3d', group: 'ventas', header: '3D' },
    { id: 'units_7d', group: 'ventas', header: '7D' },
    { id: 'units_15d', group: 'ventas', header: '15D' },
    { id: 'units_30d', group: 'ventas', header: '30D' },
    { id: 'units_trend', group: 'ventas', header: 'Tendencia' },
    // "Costos TP": the markup of TP-store operations is Markup TP; the header's tooltip says so.
    { id: 'markup', group: 'markup', header: markupHeader, ...(showTp && !tpSolo ? { title: TP_MARKUP_HINT } : {}) },
    { id: 'markup_delta', group: 'markup', header: 'vs anterior' },
    { id: 'markup_trend', group: 'markup', header: 'Tendencia 90D' },
    { id: 'markup_range', group: 'markup', header: 'Mín / Máx 90D' },
    { id: 'gross', group: 'resultado', header: canal === 'fuera' && conIva !== null ? `Facturado ${periodLabel} ${ivaLabel(conIva)}` : `Facturado ${periodLabel}` },
    ...(tpSolo ? [] : [{ id: 'total_gauss', group: 'resultado', header: 'Total Gauss' }]),
    // Por fuera only: the cost Total Gauss subtracts, named after the cost selector (mockup 2). Todo keeps mockup 1's
    // Facturado + Total Gauss, so the Rotación columns stay on screen.
    ...(canal === 'fuera'
      ? [{ id: 'costo_canal', group: 'resultado', header: `Costo (${COSTO_LABELS[costo] ?? COSTO_LABELS.costo_d})` }]
      : []),
    // `tplink.solo` (owner 21/12: "la columna de Costo tp como costo"): the TP cost its Total and Markup use, named
    // just "Costo". Not a sort: the board sorts by none of its costs.
    ...(tpSolo ? [{ id: 'costo_tp', group: 'resultado', header: 'Costo', sortable: false }] : []),
    // "Costos TP" on: Total TP next to Total Gauss, which stays.
    ...(showTp ? [{ id: 'total_tp', group: 'resultado', header: tpSolo ? 'Total' : 'Total TP' }] : []),
    // Only once the board subtracts ads: the Product Ads (net of IVA) charged to the row.
    ...(adsOn ? [{ id: 'ads_cost', group: 'publicidad', header: 'Publicidad restada (neta de aportes)' }] : []),
    { id: 'last_sale', group: 'rotacion', header: 'Última venta' },
    { id: 'ageing', group: 'rotacion', header: 'Ageing' },
    // Real now (`productos_erp.stock`): out of the "coming soon" group.
    { id: 'stock', group: 'rotacion', header: 'Stock' },
    // The Auditoría de stock's Cobertura and Veces (metricas-rotacion L1), its own figures: the whole product, ERP +
    // Full stock, ML sales of the last 30 days up to today (not the period). ML sales only, so never por fuera or in
    // "todo"; hidden until the picker shows them (`ROTACION_OCULTAS`), and read apart (`useBoardRotacion`).
    ...(canal === 'fuera' || canal === 'todo'
      ? []
      : [
          { id: 'cobertura', group: 'rotacion', header: 'Cobertura 30D a hoy', title: `${COVERAGE_HINT} ${VENTANA_ROTACION}`, sortable: false },
          { id: 'rotacion', group: 'rotacion', header: 'Veces 30D a hoy', title: `${ROTATION_HINT} ${VENTANA_ROTACION}`, sortable: false },
        ]),
    // Costo SI T3 D1: the cost is costo SI (no sell in column, no cost with sell in); the sell out is added to the
    // profit ("c/ SO"), next to the figures without it. On the Gauss basis, so never for `tplink.solo` (the backend
    // sends none).
    ...(tpSolo
      ? []
      : [
          { id: 'costo', group: 'sellin', header: 'Costo' },
          // Informative (L75: "solo trae el costo totalizado"): the product's costo SI today, per unit, next to the
          // period's frozen total. Never a sort: it is not a figure of the period.
          { id: 'costo_si', group: 'sellin', header: 'Costo SI unit.', title: COSTO_SI_HINT, sortable: false },
          ...(showTp
            ? [
                { id: 'tp_cost_unit', group: 'sellin', header: 'Costo TP unit.', title: TP_COST_UNIT_HINT, sortable: false },
                { id: 'tp_cost_period', group: 'sellin', header: 'Costo TP del período', title: TP_COST_PERIOD_HINT, sortable: false },
              ]
            : []),
          { id: 'sell_out', group: 'sellin', header: 'Sell out' },
          { id: 'total_gauss_sell', group: 'sellin', header: 'Total c/ SO' },
          // With "Costos TP" it is over the TP cost on TP operations, like the markup (owner 2026-12-11).
          { id: 'markup_sell', group: 'sellin', header: 'Markup c/ SO' },
          // ml-coupon-campaigns S5b: Total Gauss already has the seller-funded coupon taken off; these start from
          // the total with sell out and add what the coupon campaigns' aportes give back. They follow Publicidad and Costos TP like Total Gauss.
          { id: 'total_gauss_cupones', group: 'cupones', header: 'Total c/ SO y cupones' },
          { id: 'markup_cupones', group: 'cupones', header: 'Markup c/ SO y cupones' },
        ]),
  ];
  if (canSeeMargin && margenCompleto) return columns;
  if (!canSeeMargin) return columns.filter((col) => !MARGIN_COLUMNS.has(col.id));
  return columns
    .filter((col) => !MARGIN_COLUMNS.has(col.id) || BASE_MARGIN_COLUMNS.has(col.id))
    .map((col) => (BASE_MARGIN_COLUMNS.has(col.id) ? { ...col, sortable: false } : col));
}
