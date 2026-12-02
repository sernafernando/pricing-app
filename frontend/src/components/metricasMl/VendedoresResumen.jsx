import { useEffect, useState } from 'react';
import api from '../../services/api';
import TableShell from '../kit/TableShell';
import { formatMoney } from '../../utils/formatMoney';
import { formatPct, formatUnits } from '../../utils/metricasMlFormat';
import { COSTO_LABELS } from '../../utils/metricasMlCanal';
import styles from './VendedoresResumen.module.css';

const URL = '/ml-metricas/board/vendedores';
const INT_FORMAT = new Intl.NumberFormat('es-AR');
// The total row's key: no salesperson is named like this (the backend's total has `vendedor` null).
const TOTAL = '\u0000total';

const money = (value) => formatMoney(value) ?? '—';

function Clientes({ row }) {
  const cf = row.consumidor_final_operaciones;
  if (!cf) return INT_FORMAT.format(row.clientes);
  return (
    <span title={`Además ${INT_FORMAT.format(cf)} comprobantes a consumidor final (no cuentan como clientes)`} className={styles.hint}>
      {INT_FORMAT.format(row.clientes)}
    </span>
  );
}

function columnas(costo, conGanancia) {
  const numero = (key, header, render) => ({ key, header, sortable: true, align: 'right', fit: true, render });
  return [
    {
      key: 'vendedor',
      header: 'Vendedor',
      sortable: true,
      width: 200,
      fill: true,
      render: (row) => (row.key === TOTAL ? <strong>Total</strong> : row.vendedor),
    },
    numero('operaciones', 'Operaciones', (row) => INT_FORMAT.format(row.operaciones)),
    numero('unidades', 'Unidades', (row) => formatUnits(row.unidades)),
    numero('clientes', 'Clientes', (row) => <Clientes row={row} />),
    numero('ventas_sin_iva', 'Venta sin IVA', (row) => money(row.ventas_sin_iva)),
    numero('ventas_con_iva', 'Venta con IVA', (row) => money(row.ventas_con_iva)),
    ...(conGanancia
      ? [
          numero('costo', `Costo (${COSTO_LABELS[costo] ?? costo})`, (row) => money(row.costo)),
          numero('total_gauss', 'Total Gauss', (row) => money(row.total_gauss)),
          numero('markup_pct', 'Markup', (row) => formatPct(row.markup_pct)),
        ]
      : []),
  ];
}

function ordenar(rows, sort) {
  const factor = sort.dir === 'asc' ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = a[sort.key];
    const y = b[sort.key];
    if (typeof x === 'string' || typeof y === 'string') return factor * String(x ?? '').localeCompare(String(y ?? ''), 'es');
    return factor * ((x ?? -Infinity) - (y ?? -Infinity));
  });
}

/**
 * Ventas por fuera's "Resumen por vendedor" (vpf-vendedores-multi L1/L2): one row per salesperson of the fuera lines
 * the page keeps (`params` = the board's own filters, `GET /ml-metricas/board/vendedores`), sortable by any column,
 * with the total (the board's totals; customers counted once) as its last row. Cost, Total Gauss and markup are on the
 * page's cost basis (`costo`), shown only when the backend sends them (the por fuera profit view).
 */
export default function VendedoresResumen({ params, costo }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const [sort, setSort] = useState({ key: 'ventas_con_iva', dir: 'desc' });

  useEffect(() => {
    let vigente = true;
    setError(false);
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
        No se pudo cargar el resumen por vendedor. Probá de nuevo en un rato.
      </p>
    );
  }
  if (!data) return <p className={styles.message}>Cargando resumen por vendedor…</p>;

  const conGanancia = data.total?.costo !== null && data.total?.costo !== undefined;
  const filas = ordenar(
    data.rows.map((row) => ({ ...row, key: row.vendedor })),
    sort,
  );
  const rows = filas.length ? [...filas, { ...data.total, key: TOTAL }] : [];
  const onSort = (key) =>
    setSort((prev) => ({ key, dir: prev.key === key ? (prev.dir === 'desc' ? 'asc' : 'desc') : key === 'vendedor' ? 'asc' : 'desc' }));

  return (
    <TableShell
      columns={columnas(costo, conGanancia)}
      rows={rows}
      getRowKey={(row) => row.key}
      sort={sort}
      onSort={onSort}
      ariaLabel="Resumen por vendedor"
      emptyMessage="Sin ventas por fuera en el período"
    />
  );
}
