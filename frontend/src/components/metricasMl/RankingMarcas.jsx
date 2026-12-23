import { useEffect, useState } from 'react';
import { Trophy } from 'lucide-react';
import api from '../../services/api';
import { SegmentedControl } from '../kit';
import { rankingFigure, rankingSort } from './rankingMarcas';
import styles from './RankingMarcas.module.css';

// The brands shown: five, four where five do not fit (owner: "intentemos ver si entran las primeras 5 sino 4").
export const RANKING_SIZE = 5;
export const RANKING_URL = '/ml-metricas/board/ranking-marcas';

/** The selector's metrics (owner: "unidades, monto, ganancia y markup ... que venga en default por ventas"). Ventas is
 * the number of sales (operations: packs or lone orders, the Operaciones KPI's count; owner: "tiene el total de plata
 * de las ventas no la cantidad de ventas"), Monto the money. Ganancia and markup need the profit view; with sell out
 * they rank and show the figure c/ SO (metricas-auditoria S9). */
const METRICAS = [
  { value: 'operations', label: 'Ventas' },
  { value: 'gross', label: 'Monto' },
  { value: 'units', label: 'Unidades' },
  { value: 'total_gauss', label: 'Ganancia', margin: true },
  { value: 'markup', label: 'Markup', margin: true },
];

/**
 * "Ranking de marcas" (metricas-auditoria S8): the top brands of the period by the chosen metric, over the SAME
 * filters as the rest of the board (`params`, the board's own query: S10), answered by `/board/ranking-marcas` (the
 * board grouped by brand, sorted by the metric, five rows).
 */
const NINGUNA = new Set();

export default function RankingMarcas({ params, canSeeMargin = false, ocultas = NINGUNA, conSellOut = false, sinIva = false }) {
  const [metric, setMetric] = useState('operations');
  const [state, setState] = useState({ rows: [], loading: true, error: false });
  // Ganancia and markup need the whole profit view, and a fuera figure the user cannot see is not offered either.
  const options = METRICAS.filter((m) => (canSeeMargin || !m.margin) && !ocultas.has(m.value));
  const shown = options.some((m) => m.value === metric) ? metric : 'operations';
  const sort = rankingSort(shown, { conSellOut, sinIva });
  const key = JSON.stringify(params);

  useEffect(() => {
    let alive = true;
    setState((current) => ({ ...current, loading: true, error: false }));
    const { group_by: _g, dimension: _d, ...filters } = JSON.parse(key);
    const query = { ...filters, sort, sort_dir: 'desc' };
    Promise.resolve()
      .then(() => api.get(RANKING_URL, { params: query }))
      .then(({ data }) => alive && setState({ rows: (data?.rows ?? []).slice(0, RANKING_SIZE), loading: false, error: false }))
      .catch(() => alive && setState({ rows: [], loading: false, error: true }));
    return () => {
      alive = false;
    };
  }, [key, sort]);

  return (
    <section className={styles.card} aria-label="Ranking de marcas" aria-busy={state.loading}>
      <header className={styles.header}>
        <h3 className={styles.title}>
          <Trophy size={16} aria-hidden="true" />
          Ranking de marcas
        </h3>
        <SegmentedControl label="Ordenar ranking por" options={options} value={shown} onChange={setMetric} />
      </header>
      {state.error ? (
        <p className={styles.note} role="alert">
          No se pudo traer el ranking.
        </p>
      ) : !state.loading && state.rows.length === 0 ? (
        <p className={styles.note}>No hay ventas de marcas con estos filtros.</p>
      ) : (
        <ol className={styles.list}>
          {state.rows.map((row, i) => {
            const [main, secondary] = rankingFigure(row, shown, { conSellOut, sinIva });
            return (
              <li key={row.key} className={styles.item}>
                <span className={styles.position} aria-hidden="true">
                  {i + 1}
                </span>
                <span className={styles.brand} title={row.title}>
                  {row.title}
                </span>
                <strong className={styles.value} data-money>
                  {main}
                </strong>
                {secondary && <span className={styles.secondary}>{secondary}</span>}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
