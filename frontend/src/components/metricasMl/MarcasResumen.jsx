import { useEffect, useState } from 'react';
import api from '../../services/api';
import TableShell from '../kit/TableShell';
import { formatMoney } from '../../utils/formatMoney';
import { formatDeltaPct, formatPct, formatUnits } from '../../utils/metricasMlFormat';
import { formatDateOnly } from '../../utils/dateUtils';
import { COSTO_LABELS } from '../../utils/metricasMlCanal';
import styles from './MarcasResumen.module.css';

const URL = '/ml-metricas/board/marcas';
const INT_FORMAT = new Intl.NumberFormat('es-AR');
const DATE = { day: '2-digit', month: '2-digit', year: 'numeric' };
// The backend's name for the lines whose product has no brand (groups.NO_LABELS): there are no customers to open.
const SIN_MARCA = 'Sin marca';
// The columns the position can follow (Daniela D1: "por unidades netas de devoluciones o por importe sin IVA").
const RANKING_POR = ['ventas_sin_iva', 'ventas_con_iva', 'unidades'];
const SIN_OCULTAS = new Set();

const money = (value) => formatMoney(value) ?? '—';
const fecha = (iso) => (iso ? formatDateOnly(iso, DATE) : '—');
// The Venta the page's "Con IVA" switch shows (metricas-fuera-iva: without VAT by default).
const ventaKey = (conIva) => (conIva ? 'ventas_con_iva' : 'ventas_sin_iva');

/** Each brand's position (1 = biggest) by `por`, ties by name, and its share of the period's Venta shown. */
function rankear(rows, venta, por) {
  const total = rows.reduce((sum, row) => sum + (row[venta] ?? 0), 0);
  const orden = [...rows].sort((a, b) => (b[por] ?? 0) - (a[por] ?? 0) || a.marca.localeCompare(b.marca, 'es'));
  const posicion = new Map(orden.map((row, index) => [row.marca, index + 1]));
  return rows.map((row) => ({
    ...row,
    posicion: posicion.get(row.marca),
    participacion: total > 0 ? ((row[venta] ?? 0) / total) * 100 : null,
  }));
}

function ordenar(rows, sort) {
  const factor = sort.dir === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = a[sort.key];
    const y = b[sort.key];
    if (typeof x === 'string' || typeof y === 'string') return factor * String(x ?? '').localeCompare(String(y ?? ''), 'es');
    return factor * ((x ?? -Infinity) - (y ?? -Infinity)) || a.posicion - b.posicion;
  });
}

function MarcaCelda({ row }) {
  return (
    <span className={styles.marcaCelda}>
      <span className={styles.puesto} aria-label={`Puesto ${row.posicion}`}>
        {row.posicion}
      </span>
      <span className={styles.nombre} title={row.marca}>
        {row.marca}
      </span>
    </span>
  );
}

function columnas(costo, figuras, conIva) {
  const venta = ventaKey(conIva);
  const numero = (key, header, render) => ({ key, header, sortable: true, align: 'right', fit: true, render });
  return [
    { key: 'marca', header: 'Marca', sortable: true, width: 170, render: (row) => <MarcaCelda row={row} /> },
    numero('unidades', 'Unidades', (row) => formatUnits(row.unidades)),
    numero(venta, conIva ? 'Venta con IVA' : 'Venta sin IVA', (row) => money(row[venta])),
    numero('participacion', '% del total', (row) => formatPct(row.participacion)),
    numero('clientes', 'Clientes', (row) => INT_FORMAT.format(row.clientes)),
    numero('compras', 'Compras', (row) => INT_FORMAT.format(row.compras)),
    numero('ultima_venta', 'Última venta', (row) => fecha(row.ultima_venta)),
    numero('variacion_pct', 'Variación', (row) => formatDeltaPct(row.variacion_pct)),
    {
      key: 'top_clientes',
      header: 'Principales clientes',
      width: 220,
      render: (row) => (
        <span className={styles.nombre} title={row.top_clientes.join(', ')}>
          {row.top_clientes.length ? row.top_clientes.join(', ') : '—'}
        </span>
      ),
    },
    // Each figure only when the backend sends it (its own permission, metricas-vendedor-scope S3).
    ...(figuras.costo ? [numero('costo', `Costo (${COSTO_LABELS[costo] ?? costo})`, (row) => money(row.costo))] : []),
    ...(figuras.total_gauss ? [numero('total_gauss', 'Total Gauss', (row) => money(row.total_gauss))] : []),
    ...(figuras.markup_pct ? [numero('markup_pct', 'Markup', (row) => formatPct(row.markup_pct))] : []),
  ];
}

/**
 * Ventas por fuera's "Marcas" view (metricas-fuera-ranking-marcas S1, Daniela D1 "ranking por marcas"): one row per
 * brand of the fuera lines the page keeps (`params` = the board's own filters, `GET /ml-metricas/board/marcas`), ranked
 * by Venta, or by units net of returns once sorted by Unidades; the position stays with the brand on any other sort.
 * Venta and "% del total" follow the page's "Con IVA" switch (`conIva`). Cost, Total Gauss and markup are on the
 * page's cost basis (`costo`), shown only when the backend sends them, each by its own permission (`ocultas`). A
 * brand's row calls `onMarca(name)` (the page opens its customers); "Sin marca" has none to open.
 */
export default function MarcasResumen({ params, costo, conIva = false, onMarca, ocultas = SIN_OCULTAS }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const [sort, setSort] = useState(() => ({ key: ventaKey(conIva), dir: 'desc' }));
  const [rankingPor, setRankingPor] = useState('venta');

  // The switch moves the Venta column: a sort on the one it hid follows to the one it shows.
  useEffect(() => {
    setSort((prev) => (prev.key === ventaKey(!conIva) ? { ...prev, key: ventaKey(conIva) } : prev));
  }, [conIva]);

  useEffect(() => {
    let vigente = true;
    setError(false);
    setData(null);
    api
      .get(URL, { params })
      .then(({ data: body }) => vigente && setData(body))
      .catch(() => vigente && setError(true));
    return () => {
      vigente = false;
    };
  }, [params]);

  if (error) {
    return (
      <p role="alert" className={styles.message}>
        No se pudo cargar el ranking de marcas. Probá de nuevo en un rato.
      </p>
    );
  }
  if (!data) return <p className={styles.message}>Cargando ranking de marcas…</p>;

  const venta = ventaKey(conIva);
  const enviada = (key) => data.rows.some((row) => row[key] !== null && row[key] !== undefined);
  const calculadas = ['costo', 'total_gauss', 'markup_pct'].some(enviada);
  const figuras = {
    costo: calculadas && !ocultas.has('costo'),
    total_gauss: calculadas && !ocultas.has('total_gauss'),
    markup_pct: calculadas && !ocultas.has('markup'),
  };
  const rows = ordenar(
    rankear(data.rows, venta, rankingPor === 'unidades' ? 'unidades' : venta).map((row) => ({ ...row, key: row.marca })),
    sort,
  );
  const totalVenta = data.rows.reduce((sum, row) => sum + (row[venta] ?? 0), 0);
  const totalUnidades = data.rows.reduce((sum, row) => sum + (row.unidades ?? 0), 0);
  const onSort = (key) => {
    if (RANKING_POR.includes(key)) setRankingPor(key === 'unidades' ? 'unidades' : 'venta');
    setSort((prev) => ({ key, dir: prev.key === key ? (prev.dir === 'desc' ? 'asc' : 'desc') : key === 'marca' ? 'asc' : 'desc' }));
  };

  return (
    <div className={styles.vista}>
      {rows.length > 0 && (
        <section className={styles.totales} aria-label="Totales de marcas">
          <strong>{`${INT_FORMAT.format(rows.length)} marcas`}</strong>
          <span>
            {conIva ? 'Venta con IVA' : 'Venta sin IVA'}: <strong>{money(totalVenta)}</strong>
          </span>
          <span>{`${formatUnits(totalUnidades)} unidades`}</span>
          <span className={styles.secondary}>
            {rankingPor === 'unidades' ? 'Puesto por unidades netas de devoluciones' : 'Puesto por venta'}
          </span>
        </section>
      )}
      <TableShell
        columns={columnas(costo, figuras, conIva)}
        rows={rows}
        getRowKey={(row) => row.key}
        sort={sort}
        onSort={onSort}
        onRowClick={onMarca && ((row) => row.marca !== SIN_MARCA && onMarca(row.marca))}
        ariaLabel="Marcas"
        emptyMessage="Sin ventas por fuera en el período"
      />
    </div>
  );
}
