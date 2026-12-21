/**
 * The Auditoría of Métricas ML (metricas-auditoria S1-S6), what MetricasML.jsx mounts in its panels:
 *  - `useMetricasAuditoria({ canal, searchQuery, productFilters, ocultarSinStock, enabled })` -> the audit's state;
 *  - `<AuditoriaValorStock audit isVisible />`: the audit's KPI cards (stock value ERP / Full / total, units, without an
 *    active publication, with / without promo), drawn with the Métricas strip's cards;
 *  - `<AuditoriaTable audit />`: "Ver por", the tree table, its columns picker, presets, widths and pager;
 *  - `<OcultarSinStock value onChange />`: the "Ocultar sin stock" chip.
 */
export { default as useMetricasAuditoria } from './useMetricasAuditoria';
export { default as AuditoriaValorStock } from './AuditoriaValorStock';
export { default as AuditoriaTable, AuditColumnTools } from './AuditoriaTable';
export { default as useAuditColumns } from './useAuditColumns';
export { default as OcultarSinStock } from './OcultarSinStock';
export { default as AuditProductFilters } from './AuditProductFilters';
export { default as useAuditFacets } from './useAuditFacets';
