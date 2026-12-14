/**
 * The Auditoría of Métricas ML (metricas-auditoria S1-S6), what MetricasML.jsx mounts in its panels:
 *  - `useMetricasAuditoria({ canal, searchQuery, productFilters, ocultarSinStock, enabled })` -> the audit's state;
 *  - `<AuditoriaValorStock audit />`: the one Valor stock card (ERP / Full / total, USD and ARS);
 *  - `<AuditoriaTable audit />`: "Ver por", the tree table, its columns picker, presets, widths and pager;
 *  - `<OcultarSinStock value onChange />`: the "Ocultar sin stock" chip.
 */
export { default as useMetricasAuditoria } from './useMetricasAuditoria';
export { default as AuditoriaValorStock } from './AuditoriaValorStock';
export { default as AuditoriaTable } from './AuditoriaTable';
export { default as OcultarSinStock } from './OcultarSinStock';
