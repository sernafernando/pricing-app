import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import SearchInput from '../components/SearchInput';
import SegmentedControl from '../components/metricasMl/SegmentedControl';
import ProductFiltersPanel from '../components/shared/ProductFiltersPanel';
import useProductFilterOptions from '../components/publicacionesMl/useProductFilterOptions';
import { auditFilterParams } from '../components/metricasMl/auditoria/auditParams';
import { publicacionesMlAPI } from '../services/api';
import { AuditoriaTable, AuditoriaValorStock, OcultarSinStock, useMetricasAuditoria } from '../components/metricasMl/auditoria';
import { usePermisos } from '../contexts/PermisosContext';
import { isTpSolo } from '../components/ventasMl/tpMode';
import { CANAL_OPTIONS, CANALES, DEFAULT_CANAL, canalInicial, canalesPermitidos } from '../utils/metricasMlCanal';
import styles from './AuditoriaStock.module.css';

const PERMISO = 'ml_publicaciones.ver_auditoria_stock';
// The product filters, in the URL as Métricas names them: brands and categories by name, the rest by id.
const TEXT_LISTS = ['marcas', 'categorias'];
const ID_LISTS = ['subcategorias', 'pms'];

const csv = (searchParams, key) => (searchParams.get(key) ?? '').split(',').filter(Boolean);

function readProductFilters(searchParams) {
  const filters = {};
  for (const key of TEXT_LISTS) filters[key] = csv(searchParams, key);
  for (const key of ID_LISTS) filters[key] = csv(searchParams, key).map(Number).filter(Number.isInteger);
  return filters;
}

/** The Marca / Subcategoría lists under the audit's other filters (`/stock-audit/facets`); null until they answer
 * or when they fail, and the panel then offers the catalog's lists (`useProductFilterOptions`). */
function useAuditFacet(searchQuery, productFilters, enabled) {
  const [facet, setFacet] = useState(null);
  const key = JSON.stringify(auditFilterParams({ searchQuery, productFilters }));
  useEffect(() => {
    if (!enabled) return undefined;
    const controller = new AbortController();
    publicacionesMlAPI
      .stockAuditFacets(JSON.parse(key), { signal: controller.signal })
      .then((response) => setFacet(response.data?.product ?? null))
      .catch(() => {
        if (!controller.signal.aborted) setFacet(null);
      });
    return () => controller.abort();
  }, [key, enabled]);
  return facet;
}

/**
 * The Auditoría de stock as its own screen (owner 16/12: "Ítem propio en el menú lateral", out of Métricas): the
 * Valor stock card and the audit table, with the search, the Marca / Categoría / Subcategoría / PM filters, the
 * sales channel and "Ocultar sin stock" it had there. The view lives in the URL (`q`, `marcas`, `categorias`,
 * `subcategorias`, `pms`, `canal`, `sin_stock=ocultar`) so a reload or a shared link keeps it; an old
 * `/metricas-ml` link to the audit lands here (MetricasML.jsx).
 */
export default function AuditoriaStock() {
  const { permisos, tienePermiso } = usePermisos();
  const [searchParams, setSearchParams] = useSearchParams();
  // The channel drives the audit's sales columns; a viewer without Métricas' channels keeps ML, as before.
  const canales = canalesPermitidos(tienePermiso, { tpSolo: isTpSolo(permisos) });
  const pedido = searchParams.get('canal');
  const canal = canales.length ? canalInicial(CANALES.includes(pedido) ? pedido : DEFAULT_CANAL, canales) : DEFAULT_CANAL;
  const searchQuery = searchParams.get('q') ?? '';
  const productFilters = useMemo(() => readProductFilters(searchParams), [searchParams]);
  const ocultarSinStock = searchParams.get('sin_stock') === 'ocultar';
  const puedeVer = tienePermiso(PERMISO);

  const auditoria = useMetricasAuditoria({
    canal,
    searchQuery,
    productFilters,
    ocultarSinStock,
    enabled: puedeVer,
  });

  const facet = useAuditFacet(searchQuery, productFilters, puedeVer);
  const productOptions = useProductFilterOptions(productFilters, facet);

  useEffect(() => {
    document.title = 'Auditoría de stock';
  }, []);

  const setParam = (key, value) =>
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value) next.set(key, value);
        else next.delete(key);
        return next;
      },
      { replace: true },
    );

  const setProductFilters = (next) =>
    setSearchParams(
      (prev) => {
        const params = new URLSearchParams(prev);
        for (const key of [...TEXT_LISTS, ...ID_LISTS]) {
          if (next[key]?.length) params.set(key, next[key].join(','));
          else params.delete(key);
        }
        return params;
      },
      { replace: true },
    );

  if (!puedeVer) {
    return (
      <div className={styles.container}>
        <p className={styles.error}>No tenés permiso para ver la auditoría de stock.</p>
      </div>
    );
  }

  return (
    <div className={styles.container}>
      <div className={styles.filtros}>
        <SearchInput
          value={searchQuery}
          onChange={(value) => setParam('q', value)}
          debounce={400}
          className={styles.search}
          placeholder="Buscar título, MLA, SKU/EAN o producto"
        />
        <div role="group" aria-label="Filtros de producto">
          <ProductFiltersPanel value={productFilters} onChange={setProductFilters} options={productOptions} hidePm={isTpSolo(permisos)} hideMarca={isTpSolo(permisos)} />
        </div>
        {canales.length > 1 && (
          <SegmentedControl
            label="Canal"
            options={CANAL_OPTIONS.filter((option) => canales.includes(option.value))}
            value={canal}
            onChange={(value) => setParam('canal', value === DEFAULT_CANAL ? '' : value)}
          />
        )}
        <OcultarSinStock value={ocultarSinStock} onChange={(on) => setParam('sin_stock', on ? 'ocultar' : '')} />
      </div>
      <AuditoriaValorStock audit={auditoria} />
      <AuditoriaTable audit={auditoria} />
    </div>
  );
}
