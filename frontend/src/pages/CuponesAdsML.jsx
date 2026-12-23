/**
 * CuponesAdsML — the Cupones tab of ML Ads: spend on seller coupon lines applied in sales
 * (`GET /ml-ads/cupones`), grouped by cupón / tienda / MLA / campaña, and below it the coupon campaigns as ML's
 * coupon screen shows them (`CuponesCampanias`). Report only; does not change Métricas.
 *
 * Range and Actualizar go to the page header (`headerSlot`), like Display. CSV is built client-side from the
 * report already on screen.
 */
import { useState, useEffect, useCallback, useRef } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, Calendar, Download, RefreshCw, Ticket } from 'lucide-react';
import { usePermisos } from '../contexts/PermisosContext';
import { isTpSolo } from '../components/ventasMl/tpMode';
import api from '../services/api';
import { SegmentedControl } from '../components/kit';
import PhoneTable from '../components/kit/PhoneTable';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { formatSignedMoney } from '../utils/ventasMlTone';
import { daysOf, isoDay } from '../utils/displayAds';
import shell from './AportesAdsML.module.css';
import display from './DisplayAdsML.module.css';
import styles from './CuponesAdsML.module.css';
import CuponesCampanias from './CuponesCampanias';

const AGRUPAR = [
  { value: 'cupon', label: 'Cupón' },
  { value: 'tienda', label: 'Tienda' },
  { value: 'mla', label: 'MLA' },
  { value: 'campania', label: 'Campaña' },
];

const INT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const MONEY = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const formatInt = (value) => INT.format(value || 0);
const plural = (n, one, many) => `${formatInt(n)} ${n === 1 ? one : many}`;

const GROUP_HEADER = {
  cupon: 'Cupón',
  tienda: 'Tienda',
  mla: 'Publicación',
  campania: 'Campaña',
};

function csvCell(value) {
  const text = String(value ?? '');
  return /[;"\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

function downloadCsv(report) {
  const header = ['clave', 'etiqueta', 'cargo_vendedor', 'total', 'ventas', 'unidades'];
  const rows = report.grupos.map((g) => [
    g.key,
    g.label,
    MONEY.format(g.amount_seller),
    MONEY.format(g.amount_total),
    g.ventas,
    g.unidades,
  ]);
  rows.push([
    '',
    'Total',
    MONEY.format(report.amount_seller),
    MONEY.format(report.amount_total),
    report.ventas,
    report.unidades,
  ]);
  const body = [header, ...rows].map((row) => row.map(csvCell).join(';')).join('\n');
  const blob = new Blob([`\uFEFF${body}`], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `ml-ads-cupones_${report.desde}_${report.hasta}_${report.agrupar}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}

export default function CuponesAdsML({ headerSlot = null }) {
  const { tienePermiso, permisos } = usePermisos();
  // Its own permission alone (owner 21/12: "tp-link no carga nada"); the TP-Link-only view has one store.
  const puedeVerCupones = tienePermiso('ml_ads.ver_cupones');
  const tpSolo = isTpSolo(permisos);
  const agruparOpciones = tpSolo ? AGRUPAR.filter((o) => o.value !== 'tienda') : AGRUPAR;
  const today = new Date();
  const [range, setRange] = useState({
    from: isoDay(new Date(today.getFullYear(), today.getMonth(), 1)),
    to: isoDay(today),
  });
  const [agrupar, setAgrupar] = useState('cupon');
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const latestRequest = useRef(0);

  const fetchReport = useCallback(async () => {
    const request = ++latestRequest.current;
    setLoading(true);
    setLoadError(null);
    try {
      const { data } = await api.get('/ml-ads/cupones', {
        params: { desde: range.from, hasta: range.to, agrupar },
      });
      if (request !== latestRequest.current) return;
      setReport(data);
    } catch (err) {
      if (request !== latestRequest.current) return;
      setReport(null);
      setLoadError(apiErrorMessage(err, 'No se pudo cargar Cupones'));
    } finally {
      if (request === latestRequest.current) setLoading(false);
    }
  }, [range, agrupar]);

  const rangoValido = Boolean(range.from && range.to && range.from <= range.to);

  useEffect(() => {
    if (puedeVerCupones && rangoValido) fetchReport();
  }, [fetchReport, puedeVerCupones, rangoValido]);

  if (!puedeVerCupones) {
    return (
      <div className={shell.container}>
        <div className={shell.alertError} role="alert">
          <AlertTriangle size={16} /> Necesitás el permiso para ver los cupones de ML Ads.
        </div>
      </div>
    );
  }

  const shown = rangoValido ? report : null;
  const rangeDays = rangoValido ? daysOf(range.from, range.to).length : null;
  const daysChip = rangeDays === null ? null : plural(rangeDays, 'día', 'días');
  const show = (render) => (loading || !shown ? '—' : render(shown));

  const controls = (
    <div className={display.controls}>
      <div className={display.rangeBox}>
        <Calendar size={14} aria-hidden="true" />
        <label className={display.rangeField}>
          <span>Desde</span>
          <input
            type="date"
            className={display.rangeInput}
            value={range.from}
            onChange={(e) => setRange((r) => ({ ...r, from: e.target.value }))}
          />
        </label>
        <span className={display.rangeDash} aria-hidden="true">
          —
        </span>
        <label className={display.rangeField}>
          <span>Hasta</span>
          <input
            type="date"
            className={display.rangeInput}
            value={range.to}
            onChange={(e) => setRange((r) => ({ ...r, to: e.target.value }))}
          />
        </label>
        {daysChip && <span className={display.rangeDays}>{daysChip}</span>}
      </div>
      <button type="button" className={display.refresh} onClick={fetchReport} disabled={!rangoValido || loading}>
        <RefreshCw size={14} aria-hidden="true" /> Actualizar
      </button>
      <button
        type="button"
        className={styles.export}
        onClick={() => shown && downloadCsv(shown)}
        disabled={!shown || loading || shown.grupos.length === 0}
      >
        <Download size={14} aria-hidden="true" /> CSV
      </button>
    </div>
  );

  return (
    <div className={shell.container}>
      {headerSlot ? createPortal(controls, headerSlot) : controls}

      <section className={`${shell.kpis} ${styles.kpis}`} aria-label="Resumen de cupones">
        <div className={shell.kpi}>
          <span className={styles.kpiHead}>
            <span className={shell.kpiLabel}>Cargo vendedor</span>
            <Ticket size={16} aria-hidden="true" />
          </span>
          <span className={shell.kpiValue}>{show((r) => formatSignedMoney(r.amount_seller))}</span>
          <span className={shell.kpiSub}>Lo que bancamos nosotros</span>
        </div>
        <div className={shell.kpi}>
          <span className={shell.kpiLabel}>Total cupón</span>
          <span className={shell.kpiValue}>{show((r) => formatSignedMoney(r.amount_total))}</span>
          <span className={shell.kpiSub}>Descuento total del cupón</span>
        </div>
        <div className={shell.kpi}>
          <span className={shell.kpiLabel}>Ventas</span>
          <span className={shell.kpiValue}>{show((r) => formatInt(r.ventas))}</span>
          <span className={shell.kpiSub}>Órdenes con cupón en el rango</span>
        </div>
        <div className={shell.kpi}>
          <span className={shell.kpiLabel}>Unidades</span>
          <span className={shell.kpiValue}>{show((r) => formatInt(r.unidades))}</span>
          <span className={shell.kpiSub}>Ítems con cupón</span>
        </div>
      </section>

      {!rangoValido && (
        <div className={shell.alertError} role="alert">
          <AlertTriangle size={16} /> Elegí un rango válido (Desde no puede ser después de Hasta).
        </div>
      )}
      {loadError && (
        <div className={shell.alertError} role="alert">
          <AlertTriangle size={16} /> {loadError}
        </div>
      )}

      <div className={shell.toolbar}>
        <SegmentedControl label="Agrupar por" options={agruparOpciones} value={agrupar} onChange={setAgrupar} />
      </div>

      <PhoneTable className={shell.tableCard} hint>
        <table className={shell.table}>
          <thead>
            <tr>
              <th>{GROUP_HEADER[agrupar]}</th>
              <th className={shell.num}>Cargo vendedor</th>
              <th className={shell.num}>Total cupón</th>
              <th className={shell.num}>Ventas</th>
              <th className={shell.num}>Unidades</th>
            </tr>
          </thead>
          <tbody>
            {loading && (
              <tr>
                <td colSpan={5} className={shell.muted}>
                  Cargando…
                </td>
              </tr>
            )}
            {!loading && shown && shown.grupos.length === 0 && (
              <tr>
                <td colSpan={5} className={shell.muted}>
                  No hay cupones en el rango.
                </td>
              </tr>
            )}
            {!loading &&
              shown?.grupos.map((g) => (
                <tr key={g.key}>
                  <td>{g.label}</td>
                  <td className={shell.num}>{formatSignedMoney(g.amount_seller)}</td>
                  <td className={shell.num}>{formatSignedMoney(g.amount_total)}</td>
                  <td className={shell.num}>{formatInt(g.ventas)}</td>
                  <td className={shell.num}>{formatInt(g.unidades)}</td>
                </tr>
              ))}
          </tbody>
          {shown && shown.grupos.length > 0 && (
            <tfoot>
              <tr>
                <td>Total</td>
                <td className={shell.num}>{formatSignedMoney(shown.amount_seller)}</td>
                <td className={shell.num}>{formatSignedMoney(shown.amount_total)}</td>
                <td className={shell.num}>{formatInt(shown.ventas)}</td>
                <td className={shell.num}>{formatInt(shown.unidades)}</td>
              </tr>
            </tfoot>
          )}
        </table>
      </PhoneTable>

      {rangoValido && <CuponesCampanias desde={range.from} hasta={range.to} sinTienda={tpSolo} />}
    </div>
  );
}
