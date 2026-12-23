/**
 * CuponesCampanias — the seller coupon campaigns of the range as ML's coupon screen shows them
 * (`GET /ml-ads/cupones/campanias`): Ventas brutas, Unidades vendidas, Cantidad de ventas, Presupuesto consumido and
 * Retorno de inversión per campaign, grouped by store, with the last time ML was read ("Corte de ML"). Report only.
 *
 * Owner 21/12: "el desglose de campañas no cuadra con lo que dice por tienda en el mismo periodo". Each store's section
 * (`sections`) lists its campaigns, then the range's sales outside every campaign as explicit rows ("Sin asignar",
 * "Devueltas o canceladas", "Cupón pagado por ML"), then "Total <tienda>": the same figures as that store's row of the
 * Cupones tab grouped by store.
 *
 * Coupon aportes (owner 21/12, mirror of ML Ads): each campaign shows its Aportes and Neto (presupuesto consumido −
 * aportes) and, with `ml_metricas.gestionar_aportes_ads`, an "Aportes" button in the campaign's own cell (owner 22/12:
 * "en cupones no pusieron botón": a last column scrolled off-screen at 1366). It opens the campaign's detail: its
 * coupon aportes of the range (`GET /ml-ads/contributions`), each with Editar (`PUT`), and "Agregar aporte" (`POST`),
 * with the ML Ads aporte form on that campaign (channel Cupón, its seller). An order several campaigns match goes to the
 * one ML's used-coupon count points to (`ml_used`), or to the oldest when ML counted none (`oldest`); those lines and
 * the ones with no campaign are listed under "Elegir campaña", where that permission picks another
 * (`POST /ml-ads/cupones/asignaciones`).
 *
 * A "Cupón pagado por ML" row opens its sales (`CuponPagadoMLDetalle`, owner 22/12).
 */
import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, Coins } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import ModalTesla from '../components/ModalTesla';
import PhoneTable from '../components/kit/PhoneTable';
import AportesAdsMLForm from './AportesAdsMLForm';
import CuponPagadoMLDetalle from './CuponPagadoMLDetalle';
import { SIN_TIENDA, formatDay, formatWhen, money } from './cuponesFormat';
import shell from './AportesAdsML.module.css';
import styles from './CuponesAdsML.module.css';

const INT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const PCT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 2 });
const ROI = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** The table's columns without the aportes pair (Aportes, Neto), which a TP-Link-only view does not have. */
const COLUMNS = 10;
// "Elegir campaña" shows this many lines; the rest are counted.
const PICK_LIMIT = 50;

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
  sin_asignar: 'Sin asignar',
  devueltas: 'Devueltas o canceladas',
  pagado_ml: 'Cupón pagado por ML',
};

/**
 * A row that is not one campaign: an explicit bucket or the store's total, with ML's four figure columns. `onOpen`: the
 * whole row opens its detail; the button is what the keyboard reaches, and its click bubbles to the row.
 */
function FiguresRow({ label, figures, className, aportes, onOpen }) {
  return (
    <tr className={onOpen ? styles.openRow : className} onClick={onOpen} data-opens={onOpen ? '' : undefined}>
      <td>
        {onOpen ? (
          <button type="button" className={styles.openBtn}>
            {label}
          </button>
        ) : (
          label
        )}
      </td>
      <td />
      <td />
      <td />
      <td className={shell.num}>{money(figures.gross)}</td>
      <td className={shell.num}>{INT.format(figures.units)}</td>
      <td className={shell.num}>{INT.format(figures.orders)}</td>
      <td className={shell.num}>{money(figures.amount)}</td>
      <td className={shell.num}>—</td>
      <td className={shell.num}>—</td>
      {aportes && <td className={shell.num}>—</td>}
      {aportes && <td className={shell.num}>—</td>}
    </tr>
  );
}

function CampaignRow({ c, aportes, onAporte }) {
  return (
    <tr>
      <td>
        <span className={styles.campaignCell}>
          <span>{c.name}</span>
          {onAporte && (
            <button type="button" className={styles.aportesBtn} onClick={() => onAporte(c)}>
              <Coins size={14} aria-hidden="true" />
              Aportes
            </button>
          )}
        </span>
      </td>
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
      {aportes && <td className={shell.num}>{money(c.aportes)}</td>}
      {aportes && <td className={shell.num}>{money(c.net_amount)}</td>}
    </tr>
  );
}

/** One store's rows: its campaigns, the explicit rows and its total; `sinTienda` drops the store's name. */
function storeRows(section, campaigns, sinTienda, onAporte, onPaidByMl) {
  const tienda = section.tienda || SIN_TIENDA;
  const byId = new Map(campaigns.map((c) => [c.campaign_id, c]));
  return [
    !sinTienda && (
      <tr key={`store-${tienda}`} className={styles.storeRow}>
        <td colSpan={COLUMNS + 2}>{tienda}</td>
      </tr>
    ),
    ...section.rows.map((r) => {
      if (r.kind !== 'campaign') {
        return (
          <FiguresRow
            key={`${tienda}-${r.kind}`}
            label={EXPLICIT[r.kind] ?? r.kind}
            figures={r}
            aportes={!sinTienda}
            onOpen={r.kind === 'pagado_ml' ? () => onPaidByMl({ tienda: section.tienda }) : undefined}
          />
        );
      }
      const c = byId.get(r.campaign_id);
      return c ? (
        <CampaignRow key={`${tienda}-${r.campaign_id}`} c={c} aportes={!sinTienda} onAporte={onAporte} />
      ) : (
        <FiguresRow
          key={`${tienda}-${r.campaign_id}`}
          label={`Campaña ${r.campaign_id}`}
          figures={r}
          aportes={!sinTienda}
        />
      );
    }),
    <FiguresRow
      key={`${tienda}-total`}
      label={sinTienda ? 'Total' : `Total ${tienda}`}
      figures={section.total}
      className={styles.totalRow}
      aportes={!sinTienda}
    />,
  ];
}

/** A line's key carries its campaign: a reload that moves it remounts its row, so the select shows the new one. */
const lineKey = (p) => `${p.order_id}-${p.detail_index}-${p.item_index}-${p.campaign_id ?? 'none'}`;

/** What decided the campaign of a line several campaigns match. */
const DECIDED_BY = { oldest: 'la más antigua', ml_used: 'según uso en ML' };

/**
 * One line to pick: its order, day, coupon, the campaign a rule gave it (with `DECIDED_BY`) or "Sin asignar", and,
 * with the permission, a select of the campaigns it may take (its candidates; any campaign when it has none).
 */
function PickRow({ line, names, campaigns, canManage, onPick }) {
  const choices = line.candidates.length > 0 ? line.candidates : campaigns.map((c) => c.campaign_id);
  const [choice, setChoice] = useState(String(line.campaign_id ?? choices[0] ?? ''));
  const [saving, setSaving] = useState(false);
  const name = (id) => names.get(id) || `Campaña ${id}`;
  const save = async () => {
    setSaving(true);
    try {
      await onPick(line, Number(choice));
    } finally {
      setSaving(false);
    }
  };
  return (
    <tr>
      <td>{line.order_id}</td>
      <td>{formatDay(line.sold_at)}</td>
      <td className={shell.num}>{money(line.amount_seller)}</td>
      <td>{DECIDED_BY[line.how] ? `${name(line.campaign_id)} (${DECIDED_BY[line.how]})` : 'Sin asignar'}</td>
      {canManage && (
        <td>
          <span className={styles.pickControls}>
            <select
              aria-label={`Campaña de la orden ${line.order_id}`}
              className={styles.pickSelect}
              value={choice}
              onChange={(e) => setChoice(e.target.value)}
            >
              {choices.map((id) => (
                <option key={id} value={id}>
                  {name(id)}
                </option>
              ))}
            </select>
            <button type="button" className={styles.aporteBtn} disabled={saving || choice === ''} onClick={save}>
              Asignar
            </button>
          </span>
        </td>
      )}
    </tr>
  );
}

function PickSection({ pending, campaigns, canManage, onPick, error }) {
  const names = new Map(campaigns.map((c) => [c.campaign_id, c.name]));
  const shown = pending.slice(0, PICK_LIMIT);
  return (
    <section className={styles.picks} aria-label="Elegir campaña">
      <h3 className={styles.campaniasTitle}>Elegir campaña</h3>
      <p className={shell.muted}>
        Una orden que entra en varias campañas va a la que indica la cantidad de cupones usados que informa ML, o a la
        más antigua si ML no la informa; acá se puede pasar a otra. Las órdenes sin campaña también se pueden asignar.
      </p>
      {error && (
        <div className={shell.alertError} role="alert">
          <AlertTriangle size={16} /> {error}
        </div>
      )}
      <PhoneTable className={shell.tableCard}>
        <table className={shell.table}>
          <thead>
            <tr>
              <th>Orden</th>
              <th>Día</th>
              <th className={shell.num}>Cupón</th>
              <th>Campaña</th>
              {canManage && <th>Elegir</th>}
            </tr>
          </thead>
          <tbody>
            {shown.map((line) => (
              <PickRow
                key={lineKey(line)}
                line={line}
                names={names}
                campaigns={campaigns}
                canManage={canManage}
                onPick={onPick}
              />
            ))}
          </tbody>
        </table>
      </PhoneTable>
      {pending.length > shown.length && (
        <p className={shell.muted}>{`Se muestran ${shown.length} de ${INT.format(pending.length)} líneas.`}</p>
      )}
    </section>
  );
}

const KIND = {
  percentage: (a) => `${PCT.format(a.value)}%`,
  fixed_amount: (a) => money(a.value),
};
const fecha = (iso) => (iso ? iso.split('-').reverse().join('/') : '—');

/**
 * A coupon campaign's detail: its coupon aportes of the range (`GET /ml-ads/contributions`, the same list as the ML
 * Ads "Por aporte" view), each editable, and "Agregar aporte". The form is the ML Ads one, on this campaign.
 * `onSaved` tells the table to read its Aportes and Neto again.
 */
function CampaignAportes({ campaign, desde, hasta, onClose, onSaved }) {
  const [aportes, setAportes] = useState(null);
  const [error, setError] = useState(null);
  const [form, setForm] = useState(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let alive = true;
    setError(null);
    api
      .get('/ml-ads/contributions', { params: { date_from: desde, date_to: hasta } })
      .then(({ data }) => {
        if (!alive) return;
        setAportes(
          (data?.contributions ?? []).filter(
            (a) =>
              a.channel === 'coupon' && a.campaign_id === campaign.campaign_id && a.advertiser_id === campaign.seller_id,
          ),
        );
      })
      .catch((err) => {
        if (!alive) return;
        setAportes([]);
        setError(apiErrorMessage(err, 'No se pudieron cargar los aportes de la campaña'));
      });
    return () => {
      alive = false;
    };
  }, [campaign.campaign_id, campaign.seller_id, desde, hasta, reload]);

  if (form) {
    const editing = form.id != null;
    return (
      <AportesAdsMLForm
        title={`${editing ? 'Editar aporte' : 'Agregar aporte'} · ${campaign.name}`}
        initial={form}
        campaigns={[]}
        lockCampaign
        submit={(body) =>
          editing ? api.put(`/ml-ads/contributions/${form.id}`, body) : api.post('/ml-ads/contributions', body)
        }
        onClose={() => setForm(null)}
        onSaved={() => {
          setForm(null);
          setReload((n) => n + 1);
          onSaved();
        }}
      />
    );
  }

  const newAporte = {
    channel: 'coupon',
    advertiser_id: campaign.seller_id,
    campaign_id: campaign.campaign_id,
    campaign_name: campaign.name,
  };

  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      title={`Aportes · ${campaign.name}`}
      size="lg"
      footer={
        <div className={styles.detailFooter}>
          <button type="button" className={styles.detailClose} onClick={onClose}>
            Cerrar
          </button>
          <button type="button" className={styles.detailAdd} onClick={() => setForm(newAporte)}>
            Agregar aporte
          </button>
        </div>
      }
    >
      <dl className={styles.detailSummary}>
        <div>
          <dt>Presupuesto consumido</dt>
          <dd>{money(campaign.our_amount)}</dd>
        </div>
        <div>
          <dt>Aportes</dt>
          <dd>{money(campaign.aportes)}</dd>
        </div>
        <div>
          <dt>Neto</dt>
          <dd>{money(campaign.net_amount)}</dd>
        </div>
      </dl>
      {error && (
        <div className={shell.alertError} role="alert">
          <AlertTriangle size={16} /> {error}
        </div>
      )}
      {aportes === null && <p className={shell.muted}>Cargando…</p>}
      {aportes?.length === 0 && !error && <p className={shell.muted}>Esta campaña no tiene aportes en el rango.</p>}
      {aportes?.length > 0 && (
        <PhoneTable className={shell.tableCard}>
          <table className={shell.table}>
            <thead>
              <tr>
                <th>Marca</th>
                <th className={shell.num}>Aporte</th>
                <th>Vigencia</th>
                <th className={shell.num}>Cubre en el rango</th>
                <th>
                  <span className={shell.srOnly}>Editar</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {aportes.map((a) => (
                <tr key={a.id}>
                  <td>{a.brand || '—'}</td>
                  <td className={shell.num}>{KIND[a.kind] ? KIND[a.kind](a) : a.value}</td>
                  <td>{`${fecha(a.date_from)} – ${fecha(a.date_to)}`}</td>
                  <td className={shell.num}>{money(a.covered)}</td>
                  <td>
                    <button type="button" className={styles.aporteBtn} onClick={() => setForm(a)}>
                      Editar
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </PhoneTable>
      )}
    </ModalTesla>
  );
}

/** `sinTienda`: a TP-Link-only user's view, which has one store: no store name (the backend sends only its own). */
export default function CuponesCampanias({ desde, hasta, sinTienda = false }) {
  const { tienePermiso } = usePermisos();
  const canManage = !sinTienda && tienePermiso('ml_metricas.gestionar_aportes_ads');
  const [report, setReport] = useState(null);
  const [aporteFor, setAporteFor] = useState(null);
  // The "Cupón pagado por ML" row whose sales are open: `{ tienda }`, null for the sales with no store.
  const [paidByMl, setPaidByMl] = useState(null);
  const [pickError, setPickError] = useState(null);
  // Bumped after a saved aporte or a pick, so the table is read again.
  const [reload, setReload] = useState(0);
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
  }, [desde, hasta, reload]);

  const campaigns = report?.campaigns ?? [];
  // The detail reads its campaign from the newest report, so a saved aporte shows in its Aportes and Neto too.
  const aporteCampaign =
    aporteFor &&
    (campaigns.find((c) => c.campaign_id === aporteFor.campaign_id && c.seller_id === aporteFor.seller_id) ??
      aporteFor);
  const sections = report?.sections ?? [];
  const pending = report?.pending ?? [];
  const columns = COLUMNS + (sinTienda ? 0 : 2);

  const pick = async (line, campaignId) => {
    setPickError(null);
    try {
      await api.post('/ml-ads/cupones/asignaciones', {
        order_id: line.order_id,
        detail_index: line.detail_index,
        item_index: line.item_index,
        campaign_id: campaignId,
      });
      setReload((n) => n + 1);
    } catch (err) {
      setPickError(apiErrorMessage(err, 'No se pudo asignar la campaña'));
    }
  };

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

      <PhoneTable className={styles.campaniasCard}>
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
              {!sinTienda && <th className={shell.num}>Aportes</th>}
              {!sinTienda && <th className={shell.num}>Neto</th>}
            </tr>
          </thead>
          <tbody>
            {loading && (
              <tr>
                <td colSpan={columns} className={shell.muted}>
                  Cargando…
                </td>
              </tr>
            )}
            {!loading && report && campaigns.length === 0 && sections.length === 0 && (
              <tr>
                <td colSpan={columns} className={shell.muted}>
                  No hay campañas de cupón en el rango.
                </td>
              </tr>
            )}
            {!loading &&
              sections.flatMap((section) =>
                storeRows(section, campaigns, sinTienda, canManage ? setAporteFor : null, setPaidByMl),
              )}
          </tbody>
        </table>
      </PhoneTable>

      {!loading && pending.length > 0 && (
        <PickSection
          pending={pending}
          campaigns={campaigns}
          canManage={canManage}
          onPick={pick}
          error={pickError}
        />
      )}

      {paidByMl && (
        <CuponPagadoMLDetalle
          desde={desde}
          hasta={hasta}
          tienda={paidByMl.tienda}
          sinTienda={sinTienda}
          onClose={() => setPaidByMl(null)}
        />
      )}

      {aporteCampaign && (
        <CampaignAportes
          campaign={aporteCampaign}
          desde={desde}
          hasta={hasta}
          onClose={() => setAporteFor(null)}
          onSaved={() => setReload((n) => n + 1)}
        />
      )}
    </section>
  );
}
