import ProductFiltersPanel from '../../shared/ProductFiltersPanel';
import useProductFilterOptions from '../../publicacionesMl/useProductFilterOptions';

/**
 * The Marca / Categoría / Subcategoría / PM filters of the Auditoría view of Métricas: the board's panel with the
 * lists the audit itself offers under its other filters (`facet`, the `product` part of `useAuditFacets`), or the
 * catalog's while that answers or when it fails. A component of its own because its option hooks only belong to this
 * view: the board's facets come with the board.
 */
export default function AuditProductFilters({ value, onChange, facet = null, hidePm = false, hideMarca = false }) {
  const options = useProductFilterOptions(value, facet);
  return <ProductFiltersPanel value={value} onChange={onChange} options={options} hidePm={hidePm} hideMarca={hideMarca} />;
}
