import { useEffect } from 'react';
import { useSearchParams } from 'react-router-dom';
import SearchInput from '../components/SearchInput';
import SegmentedControl from '../components/metricasMl/SegmentedControl';
import { AuditoriaTable, AuditoriaValorStock, OcultarSinStock, useMetricasAuditoria } from '../components/metricasMl/auditoria';
import { usePermisos } from '../contexts/PermisosContext';
import { isTpSolo } from '../components/ventasMl/tpMode';
import { CANAL_OPTIONS, CANALES, DEFAULT_CANAL, canalInicial, canalesPermitidos } from '../utils/metricasMlCanal';
import styles from './AuditoriaStock.module.css';

const PERMISO = 'ml_publicaciones.ver_auditoria_stock';
const SIN_FILTROS = {};

/**
 * The Auditoría de stock as its own screen (owner 16/12: "Ítem propio en el menú lateral", out of Métricas): the
 * Valor stock card and the audit table, with the search, the sales channel and "Ocultar sin stock" it had there.
 * The view lives in the URL (`q`, `canal`, `sin_stock=ocultar`) so a reload or a shared link keeps it; an old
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
  const ocultarSinStock = searchParams.get('sin_stock') === 'ocultar';
  const puedeVer = tienePermiso(PERMISO);

  const auditoria = useMetricasAuditoria({
    canal,
    searchQuery,
    productFilters: SIN_FILTROS,
    ocultarSinStock,
    enabled: puedeVer,
  });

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
