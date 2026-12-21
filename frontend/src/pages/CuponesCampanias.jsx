/**
 * CuponesCampanias — the seller coupon campaigns of the range as ML's coupon screen shows them
 * (`GET /ml-ads/cupones/campanias`): Ventas brutas, Unidades vendidas, Cantidad de ventas, Presupuesto consumido and
 * Retorno de inversión per campaign, grouped by store, with the last time ML was read ("Corte de ML"). Report only.
 *
 * Owner 21/12: "el desglose de campañas no cuadra con lo que dice por tienda en el mismo periodo". Each store's section
 * (`sections`) lists its campaigns, then the range's sales outside every campaign as explicit rows ("Por elegir", "Sin
 * asignar", "Devueltas o canceladas", "Cupón pagado por ML"), then "Total <tienda>": the same figures as that store's
 * row of the Cupones tab grouped by store.
 */
import { useEffect, useRef, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import api from '../services/api';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import shell from './AportesAdsML.module.css';
import styles from './CuponesAdsML.module.css';

const INT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const MONEY = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const PCT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 2 });
const ROI = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
// Buenos Aires is UTC-3 all year (no daylight saving), so its wall clock is the UTC one moved back 3 hours.
const BA_OFFSET_MS = 3 * 60 * 60 * 1000;
const pad = (n) => String(n).padStart(2, '0');
const baClock = (iso) => new Date(Date.parse(iso) - BA_OFFSET_MS);
const formatDay = (iso) => {
  const d = baClock(iso);
  return `${pad(d.getUTCDate())}/${pad(d.getUTCMonth() + 1)}`;
};
const formatWhen = (iso) => {
  const d = baClock(iso);
  return `${formatDay(iso)} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
};

const SIN_TIENDA = 'Sin tienda';
const COLUMNS = 10;

const money = (value) => `$ ${MONEY.format(value || 0)}`;
const day = (iso) => (iso ? formatDay(iso) : '…');

function periodo(c) {
  return `${day(c.start_date)} – ${day(c.finish_date)}`;
}

function minTope(c) {
  const min = c.min_purchase == null ? '—' : money(c.min_purchase);
  const tope = c.max_discount == null ? '—' : money(c.max_discount);
  return `${min} / ${tope}`;
}

const EXPLICIT = {
  por_elegir: 'Por elegir',
  sin_asignar: 'Sin asignar',
  devueltas: 'Devueltas o canceladas',
  pagado_ml: 'Cupón pagado por ML',
};

/** A row that is not one campaign: an explicit bucket or the store's total, with ML's four figure columns. */
function FiguresRow({ label, figures, className }) {
  return (
    <tr className={className}>
      <td>{label}</td>
      <td />
      <td />
      <td />
      <td className={shell.num}>{money(figures.gross)}</td>
      <td className={shell.num}>{INT.format(figures.units)}</td>
      <td className={shell.num}>{INT.format(figures.orders)}</td>
      <td className={shell.num}>{money(figures.amount)}</td>
      <td className={shell.num}>—</td>
      <td className={shell.num}>—</td>
    </tr>
  );
}

function CampaignRow({ c }) {
  return (
    <tr>
      <td>{c.name}</td>
      <td className={styles.periodo}>{periodo(c)}</td>
      <td className={shell.num}>{c.percentage == null ? '—' : `${PCT.format(c.percentage)}%`}</td>
      <td className={shell.num}>{minTope(c)}</td>
      <td className={shell.num}>{money(c.gross)}</td>
      <td className={shell.num}>{INT.format(c.units)}</td>
      <td className={shell.num}>{INT.format(c.our_orders)}</td>
      <td className={shell.num}>{money(c.our_amount)}</td>
      <td className={shell.num}>{c.roi == null ? '—' : `${ROI.format(c.roi)}x`}</td>
      <td className={shell.num}>
        {c.ml_consumed == null
          ? '—'
          : `${money(c.ml_consumed)} · ${INT.format(c.ml_used_coupons ?? 0)} ${c.ml_used_coupons === 1 ? 'cupón' : 'cupones'}`}
      </td>
    </tr>
  );
}

/** One store's rows: its campaigns, the explicit rows and its total; `sinTienda` drops the store's name. */
function storeRows(section, campaigns, sinTienda) {
  const tienda = section.tienda || SIN_TIENDA;
  const byId = new Map(campaigns.map((c) => [c.campaign_id, c]));
  return [
    !sinTienda && (
      <tr key={`store-${tienda}`} className={styles.storeRow}>
        <td colSpan={COLUMNS}>{tienda}</td>
      </tr>
    ),
    ...section.rows.map((r) => {
      if (r.kind !== 'campaign') {
        return <FiguresRow key={`${tienda}-${r.kind}`} label={EXPLICIT[r.kind] ?? r.kind} figures={r} />;
      }
      const c = byId.get(r.campaign_id);
      return c ? (
        <CampaignRow key={`${tienda}-${r.campaign_id}`} c={c} />
      ) : (
        <FiguresRow key={`${tienda}-${r.campaign_id}`} label={`Campaña ${r.campaign_id}`} figures={r} />
      );
    }),
    <FiguresRow key={`${tienda}-total`} label={sinTienda ? 'Total' : `Total ${tienda}`} figures={section.total} className={styles.totalRow} />,
  ];
}

/** `sinTienda`: a TP-Link-only user's view, which has one store: no store name (the backend sends only its own). */
export default function CuponesCampanias({ desde, hasta, sinTienda = false }) {
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const latestRequest = useRef(0);

  useEffect(() => {
    const request = ++latestRequest.current;
    setLoading(true);
    setLoadError(null);
    api
      .get('/ml-ads/cupones/campanias', { params: { desde, hasta } })
      .then(({ data }) => {
        if (request === latestRequest.current) setReport(data);
      })
      .catch((err) => {
        if (request !== latestRequest.current) return;
        setReport(null);
        setLoadError(apiErrorMessage(err, 'No se pudieron cargar las campañas de cupón'));
      })
      .finally(() => {
        if (request === latestRequest.current) setLoading(false);
      });
  }, [desde, hasta]);

  const campaigns = report?.campaigns ?? [];
  const sections = report?.sections ?? [];

  return (
    <section className={styles.campanias} aria-label="Campañas de cupón">
      <header className={styles.campaniasHead}>
        <h2 className={styles.campaniasTitle}>Campañas de cupón</h2>
        <span className={styles.corte}>
          {report?.synced_at ? `Corte de ML: ${formatWhen(report.synced_at)}` : 'Corte de ML: —'}
        </span>
      </header>

      {loadError && (
        <div className={shell.alertError} role="alert">
          <AlertTriangle size={16} /> {loadError}
        </div>
      )}

      <div className={shell.tableCard}>
        <table className={shell.table}>
          <thead>
            <tr>
              <th>Campaña</th>
              <th>Período</th>
              <th className={shell.num}>%</th>
              <th className={shell.num}>Mín / Tope</th>
              <th className={shell.num}>Ventas brutas</th>
              <th className={shell.num}>Unidades vendidas</th>
              <th className={shell.num}>Cantidad de ventas</th>
              <th className={shell.num}>Presupuesto consumido</th>
              <th className={shell.num}>Retorno de inversión</th>
              <th className={shell.num}>Según ML</th>
            </tr>
          </thead>
          <tbody>
            {loading && (
              <tr>
                <td colSpan={COLUMNS} className={shell.muted}>
                  Cargando…
                </td>
              </tr>
            )}
            {!loading && report && campaigns.length === 0 && sections.length === 0 && (
              <tr>
                <td colSpan={COLUMNS} className={shell.muted}>
                  No hay campañas de cupón en el rango.
                </td>
              </tr>
            )}
            {!loading && sections.flatMap((section) => storeRows(section, campaigns, sinTienda))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
