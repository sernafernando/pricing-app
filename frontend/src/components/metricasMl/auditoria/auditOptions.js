/** The Auditoría de stock view's hideable columns and KPI cards (auditoria-stock S3, S7, L6). The columns are kept in
 * the user's saved layout (pubml-columnas-presets), the KPI cards per browser (`useHiddenKpis`). The product column is
 * always shown. */

/** The audit table's column groups (`StockAuditTable`); the picker shows each as one block. */
export const AUDIT_GROUPS = {
  STOCK: 'Stock (unidades)',
  VALOR: 'Valor stock (USD · ARS)',
  VENTAS: 'Ventas (unidades)',
  MARKUP: 'Markup c/ SO',
  RESULTADO: 'Resultado',
  ROTACION: 'Rotación',
};
const { STOCK, VALOR, VENTAS, MARKUP, RESULTADO, ROTACION } = AUDIT_GROUPS;

/**
 * Every hideable column in the table's default order, with its group and the permission it needs (`sales`,
 * `margin`). Keep it in step with `StockAuditTable`'s columns.
 */
export const AUDIT_COLUMN_OPTIONS = [
  { id: 'tipo', label: 'Tipo' },
  { id: 'estado', label: 'Estado' },
  { id: 'promos_aplicadas', label: 'Promos aplicadas' },
  { id: 'unidades_erp', label: 'Stock ERP', group: STOCK },
  { id: 'unidades_full', label: 'Stock Full', group: STOCK },
  { id: 'unidades_total', label: 'Stock total', group: STOCK },
  { id: 'valor_erp', label: 'Valor ERP', group: VALOR },
  { id: 'valor_full', label: 'Valor Full', group: VALOR },
  { id: 'valor_total', label: 'Valor total', group: VALOR },
  { id: 'unidades_7d', label: 'Ventas 7D', group: VENTAS, sales: true },
  { id: 'unidades_30d', label: 'Ventas 30D', group: VENTAS, sales: true },
  { id: 'units_trend', label: 'Tendencia de ventas', group: VENTAS, sales: true },
  { id: 'markup', label: 'Markup actual', group: MARKUP, margin: true },
  { id: 'markup_siso', label: 'Markup actual c/ SO', group: MARKUP, margin: true },
  { id: 'markup_30d', label: 'Markup real 30D', group: MARKUP, sales: true, margin: true },
  { id: 'markup_trend', label: 'Tendencia de markup', group: MARKUP, sales: true, margin: true },
  { id: 'facturado_30d', label: 'Facturado 30D', group: RESULTADO, sales: true },
  { id: 'total_gauss_30d', label: 'Total Gauss 30D', group: RESULTADO, sales: true, margin: true },
  { id: 'ultima_venta', label: 'Última venta', group: ROTACION, sales: true },
  { id: 'ageing', label: 'Ageing', group: ROTACION, sales: true },
  { id: 'cobertura', label: 'Días de cobertura', group: ROTACION, sales: true },
];

/** The units column of the page's period ("Ventas 7D", "Ventas mes"): Métricas' own word for the period. */
export const periodUnitsLabel = (periodLabel) => `Ventas ${periodLabel}`;

// The periods whose units already have a column: the 7D and 30D windows end on the period's last day, so for those
// periods the period's units are "Ventas 7D" / "Ventas 30D" themselves.
const WINDOW_PERIODS = new Set(['7D', '30D']);

/** Whether the period's units get their own column: not for a period that is one of the 7D / 30D windows. */
export const hasPeriodUnits = (periodLabel) => Boolean(periodLabel) && !WINDOW_PERIODS.has(periodLabel);

// The sales figures the period drives (S8): their "30D" says the period instead, as the Board's columns do.
const PERIOD_FIGURES = new Set(['markup_30d', 'facturado_30d', 'total_gauss_30d']);

/**
 * The columns the viewer may see. With a `periodLabel` (the audit inside Métricas, whose Período drives the sales)
 * Facturado / Total Gauss / Markup real are named by the period and the period's units column joins Ventas. `ivaLabel`
 * ("sin IVA" / "con IVA", Por fuera's) follows Facturado, as on the Board.
 */
export const auditColumnOptions = ({ canSeeSales, canSeeMargin, periodLabel = null, ivaLabel = null }) =>
  AUDIT_COLUMN_OPTIONS.flatMap((option) => {
    if ((option.sales && !canSeeSales) || (option.margin && !canSeeMargin)) return [];
    const label = periodLabel && PERIOD_FIGURES.has(option.id) ? option.label.replace('30D', periodLabel) : option.label;
    const named = { ...option, label: ivaLabel && option.id === 'facturado_30d' ? `${label} ${ivaLabel}` : label };
    // The period's units lead the Ventas group, as the Board's units column does.
    return hasPeriodUnits(periodLabel) && option.id === 'unidades_7d'
      ? [{ id: 'unidades_periodo', label: periodUnitsLabel(periodLabel), group: VENTAS, sales: true }, named]
      : [named];
  });

export const AUDIT_KPIS_STORAGE_KEY = 'publicaciones-ml.auditoria.kpis-ocultos';

/** The KPI cards the page's "Indicadores" picker lists (the audit's own, kept under its old storage key). */
export const AUDIT_KPI_OPTIONS = [
  { id: 'valor_erp', label: 'Valor stock ERP' },
  { id: 'valor_full', label: 'Valor stock Full' },
  { id: 'valor_total', label: 'Valor stock total' },
  { id: 'unidades', label: 'Unidades' },
  { id: 'sin_publicacion_activa', label: 'Con stock sin publicación activa' },
  { id: 'promo', label: 'Productos con stock' },
];

/**
 * The audit's columns as the page's column layout reads them (pubml-columnas-presets S1, S2): the product column
 * first and fixed, then every hideable one the viewer may see, in the table's order.
 */
export const auditColumnLayout = (permissions) => [
  { key: 'descripcion', label: 'Producto' },
  ...auditColumnOptions(permissions).map(({ id, label, group }) => ({ key: id, label, group })),
];
