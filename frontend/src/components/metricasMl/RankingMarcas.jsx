import { useEffect, useState } from 'react';
import { Trophy } from 'lucide-react';
import api from '../../services/api';
import { SegmentedControl } from '../kit';
import { rankingFigure, rankingSort } from './rankingMarcas';
import styles from './RankingMarcas.module.css';

// The brands shown (owner: "las primeras 5").
export const RANKING_SIZE = 5;
export const RANKING_URL = '/ml-metricas/board/ranking-marcas';

/** The figures of a brand, all shown at once, and the orders the selector offers (owner: "unidades, monto, ganancia y markup ... que venga en default por ventas"). Ventas is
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

const NINGUNA = new Set();

/**
 * "Ranking de marcas" (metricas-auditoria S8): the top brands of the period with every figure (owner 28/12: "todos los
 * datos en una sola vista, que solo se pueda ordenar por el otro tipo de dato"), over the SAME filters as the rest of
 * the board (`params`, the board's own query: S10), answered by `/board/ranking-marcas` (the board grouped by brand,
 * sorted by the chosen order, five rows). The order can change which brands are the five, so the server is asked.
 */

export default function RankingMarcas({ params, canSeeMargin = false, ocultas = NINGUNA, conSellOut = false, sinIva = false }) {
  const [metric, setMetric] = useState('operations');
  const [state, setState] = useState({ rows: [], loading: true, error: false });
  // Ganancia and markup need the whole profit view, and a fuera figure the user cannot see is not offered either.
  const options = METRICAS.filter((m) => (canSeeMargin || !m.margin) && !ocultas.has(m.value));
  const shown = options.some((m) => m.value === metric) ? metric : 'operations';
  const sort = rankingSort(shown, { conSellOut, sinIva });
  const key = JSON.stringify(params);

  useEffect(() => {
    const controller = new AbortController();
    let alive = true;
    setState((current) => ({ ...current, loading: true, error: false }));
    const { group_by: _g, dimension: _d, ...filters } = JSON.parse(key);
    // `/board` already brings the KPIs and the chip counts: the rows alone take the server half the time.
    const query = { ...filters, sort, sort_dir: 'desc', only_rows: true };
    Promise.resolve()
      .then(() => api.get(RANKING_URL, { params: query, signal: controller.signal }))
      .then(({ data }) => alive && setState({ rows: (data?.rows ?? []).slice(0, RANKING_SIZE), loading: false, error: false }))
      .catch(() => alive && setState({ rows: [], loading: false, error: true }));
    return () => {
      alive = false;
      controller.abort();
    };
  }, [key, sort]);

  return (
    <section className={styles.card} aria-label="Ranking de marcas" aria-busy={state.loading}>
      <header className={styles.header}>
        <h3 className={styles.title}>
          <Trophy size={16} aria-hidden="true" />
          Ranking de marcas
        </h3>
        <div className={styles.order}>
          <span className={styles.orderLabel}>Ordenar por</span>
          <SegmentedControl label="Ordenar ranking por" options={options} value={shown} onChange={setMetric} />
        </div>
      </header>
      {state.error ? (
        <p className={styles.note} role="alert">
          No se pudo traer el ranking.
        </p>
      ) : state.rows.length === 0 ? (
        !state.loading && <p className={styles.note}>No hay ventas de marcas con estos filtros.</p>
      ) : (
        <table className={styles.table}>
          <thead>
            <tr>
              <th scope="col" className={styles.position}>
                Puesto
              </th>
              <th scope="col" className={styles.brand}>
                Marca
              </th>
              {options.map(({ value, label }) => (
                <th key={value} scope="col" className={value === shown ? styles.sorted : undefined} aria-sort={value === shown ? 'descending' : undefined}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {state.rows.map((row, i) => (
              <tr key={row.key}>
                <td className={styles.position}>
                  <span className={styles.badge}>{i + 1}</span>
                </td>
                <th scope="row" className={styles.brand} title={row.title}>
                  <span className={styles.name}>{row.title}</span>
                </th>
                {options.map(({ value, label }) => {
                  const [main, secondary] = rankingFigure(row, value, { conSellOut, sinIva });
                  return (
                    <td key={value} data-figure={value} className={value === shown ? styles.sorted : undefined}>
                      {/* The column's name, read next to the figure on a phone, where the header row is gone. */}
                      <span className={styles.label}>{label}</span>
                      <strong className={styles.value} data-money>
                        {main || '—'}
                      </strong>
                      {secondary && <span className={styles.secondary}>{secondary}</span>}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
