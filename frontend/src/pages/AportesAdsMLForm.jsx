/**
 * AportesAdsMLForm — the modal form of a brand contribution (ml-ads-brand-contribution S10), laid out as the Stitch
 * "Agregar aporte" modal (ml-ads-contribution-redesign S4).
 *
 * The page decides where the body goes through `submit(body)` (`POST /ml-ads/contributions` or a PUT, which need
 * `ml_metricas.gestionar_aportes_ads`, S7), so the same form serves any write of a contribution. A fixed amount
 * must say how it settles and a percentage must not (S6): the backend answers 422 otherwise, so the body carries
 * `settlement` only for a fixed amount. The backend's 422 message (overlapping range, unknown campaign) is shown in
 * the form, which stays open. While the body is complete, `GET /ml-ads/contributions/preview` says what it would
 * cover; a failed preview just shows nothing.
 *
 * ml-ads-aportes-robust: the brand is picked from `GET /marcas` and is mandatory (S1); a fixed amount can be typed
 * with IVA, which the backend stores without it (S2); a `full` amount above the range cost is saved only after
 * confirming it (S3); and the form says when the range ends after the last day with Ads data (S4).
 *
 * ml-ads-aportes-vista S5 (Stitch 7512c518): the channel comes right after the brand. A Display aporte names one
 * campaign of the Display catalog (`GET /ml-ads/display`) or the advertiser's whole Display account ("Toda la cuenta",
 * sent as `campaign_id: null`), and its preview reads as one sentence on the Display spend. An edit keeps its channel
 * and campaign, as the backend requires.
 *
 * Coupon aportes (owner 21/12, mirror of ML Ads): the "Cupón" channel names one seller coupon campaign of
 * `GET /ml-ads/cupones/campanias` (seeded ones, with a negative id, included) and sends its seller as `advertiser_id`;
 * a percentage is of the seller-funded coupon cost (`coupon_fee`).
 */
import { useState, useEffect, useRef } from 'react';
import { AlertTriangle } from 'lucide-react';
import ModalTesla from '../components/ModalTesla';
import { SegmentedControl } from '../components/kit';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import { formatSignedMoney } from '../utils/ventasMlTone';
import { formatDate } from '../utils/displayAds';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { advertiserLabel } from '../utils/aportesScope';
import styles from './AportesAdsMLForm.module.css';

const CHANNELS = [
  { value: 'product_ads', label: 'Product Ads' },
  { value: 'display', label: 'Display' },
  { value: 'coupon', label: 'Cupón' },
];

/** The days back the coupon campaign list reaches: enough for the seeded October and November campaigns. */
const COUPON_DAYS = 90;

const kindsOf = (channel) => [
  { value: 'percentage', label: channel === 'coupon' ? 'Porcentaje del costo del cupón' : 'Porcentaje del costo' },
  { value: 'fixed_amount', label: 'Monto fijo' },
];

const SETTLEMENTS = [
  { value: 'full', title: 'Se recibe todo', text: 'La marca paga el monto completo aunque la campaña gaste menos.' },
  { value: 'refund_difference', title: 'Devuelve la diferencia', text: 'Si la campaña gasta menos, solo cuenta lo gastado.' },
];

const PREVIEW_DELAY_MS = 300;

/** The campaign choice's value: `adv-campaign`, or `adv-all` for a Display aporte over the whole account. */
const WHOLE_ACCOUNT = 'all';
function campaignKey(advertiserId, campaignId, channel = 'product_ads') {
  if (campaignId != null) return `${advertiserId}-${campaignId}`;
  return channel === 'display' && advertiserId != null ? `${advertiserId}-${WHOLE_ACCOUNT}` : '';
}
const wholeAccount = (key) => key.endsWith(`-${WHOLE_ACCOUNT}`);
/** `[advertiser, campaign]` of a choice's value; the campaign id may be negative (a seeded coupon campaign). */
function splitKey(key) {
  const at = key.indexOf('-');
  return [key.slice(0, at), key.slice(at + 1)];
}

/**
 * The form state from `initial`, shaped like the API's contribution: a new one passes `advertiser_id` and
 * `campaign_id` (or nothing, to choose the campaign in the form), so every other field starts empty.
 */
function initialForm(initial) {
  const channel = initial.channel || 'product_ads';
  return {
    channel,
    campaign: campaignKey(initial.advertiser_id, initial.campaign_id, channel),
    kind: initial.kind || 'percentage',
    value: initial.value == null ? '' : String(initial.value),
    settlement: initial.settlement || '',
    dateFrom: initial.date_from || '',
    dateTo: initial.date_to || '',
    brand: initial.brand || '',
    note: initial.note || '',
    ivaIncluded: false,
    confirmOverSpend: false,
  };
}

function payloadOf(form) {
  const [advertiserId, campaignId] = splitKey(form.campaign);
  const body = {
    advertiser_id: Number(advertiserId),
    campaign_id: campaignId === WHOLE_ACCOUNT ? null : Number(campaignId),
    kind: form.kind,
    value: Number(form.value),
    date_from: form.dateFrom,
    date_to: form.dateTo,
    brand: form.brand.trim() || null,
    note: form.note.trim() || null,
  };
  // Product Ads is the backend's default channel, so its body stays as it always was.
  if (form.channel !== 'product_ads') body.channel = form.channel;
  if (form.kind === 'fixed_amount') {
    body.settlement = form.settlement;
    if (form.ivaIncluded) body.iva_included = true;
  }
  return body;
}

/** What blocks saving; `previewing` skips the brand, which changes nothing the preview counts. */
function validate(form, { previewing = false } = {}) {
  if (!previewing && !form.brand.trim()) return 'Elegí la marca.';
  if (!form.campaign) return 'Elegí la campaña.';
  if (!(Number(form.value) > 0)) return 'El valor tiene que ser mayor a cero.';
  if (form.kind === 'percentage' && Number(form.value) > 100) return 'Un porcentaje no puede superar 100.';
  if (form.kind === 'fixed_amount' && !form.settlement) return 'Elegí si se recibe todo o se devuelve la diferencia.';
  if (!form.dateFrom || !form.dateTo) return 'Completá el rango de fechas.';
  if (form.dateFrom > form.dateTo) return 'La fecha desde no puede ser posterior a la fecha hasta.';
  return null;
}

// What a full amount goes over: one campaign's cost, or the whole Display account's when the aporte covers the account.
const overSpendTarget = (form) =>
  form.channel === 'display' && wholeAccount(form.campaign) ? 'la cuenta de Display' : 'la campaña';
// The over-spend is measured on one campaign, kind, amount (with or without IVA), range and settlement: changing any
// of them asks again.
const RESETS_OVER_SPEND = new Set(['campaign', 'kind', 'value', 'ivaIncluded', 'dateFrom', 'dateTo', 'settlement']);

/** A `full` amount the backend flags above the range spend (S3): by the preview, or by a save it rejected on `value`. */
const fullAmount = (form) => form.kind === 'fixed_amount' && form.settlement === 'full';

/**
 * The brand list (`GET /marcas`), keeping an edited aporte's brand visible even when the list lacks it. `failed`
 * says the list could not load, so the form can say why no brand can be picked.
 */
function useMarcas(current) {
  const [state, setState] = useState({ marcas: [], failed: false });
  useEffect(() => {
    let active = true;
    api
      .get('/marcas')
      .then((response) => active && setState({ marcas: response.data?.marcas ?? [], failed: false }))
      .catch(() => active && setState({ marcas: [], failed: true }));
    return () => {
      active = false;
    };
  }, []);
  const marcas = current && !state.marcas.includes(current) ? [current, ...state.marcas] : state.marcas;
  return { marcas, failed: state.failed };
}

/** Today as `YYYY-MM-DD` in local time: the window of the Display catalog request. */
const today = () => new Date().toLocaleDateString('en-CA');

/**
 * The Display catalog, asked once the form is on Display. `GET /ml-ads/display` lists every catalog campaign whatever
 * the range, so one day is enough. `failed` says the list could not load; `retry()` asks again in place.
 */
function useDisplayCampaigns(enabled) {
  const [state, setState] = useState({ campaigns: [], failed: false });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!enabled) return undefined;
    let active = true;
    const day = today();
    api
      .get('/ml-ads/display', { params: { date_from: day, date_to: day } })
      .then((response) => active && setState({ campaigns: response.data?.campaigns ?? [], failed: false }))
      .catch(() => active && setState({ campaigns: [], failed: true }));
    return () => {
      active = false;
    };
  }, [enabled, attempt]);
  const retry = () => {
    setState({ campaigns: [], failed: false });
    setAttempt((n) => n + 1);
  };
  return { ...state, retry };
}

/** Today minus `days`, as `YYYY-MM-DD` in local time. */
const daysAgo = (days) => {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toLocaleDateString('en-CA');
};

/**
 * The seller coupon campaigns, asked once the form is on Cupón: those live in the last `COUPON_DAYS` days, which take in
 * the seeded October and November ones; an older campaign being edited stays listed through `couponOptions`. `failed` says the list could not load.
 */
function useCouponCampaigns(enabled) {
  const [state, setState] = useState({ campaigns: [], failed: false });
  useEffect(() => {
    if (!enabled) return undefined;
    let active = true;
    api
      .get('/ml-ads/cupones/campanias', { params: { desde: daysAgo(COUPON_DAYS), hasta: today() } })
      .then((response) => active && setState({ campaigns: response.data?.campaigns ?? [], failed: false }))
      .catch(() => active && setState({ campaigns: [], failed: true }));
    return () => {
      active = false;
    };
  }, [enabled]);
  return state;
}

/** The coupon choices, "name · store"; the edited or preselected campaign stays listed even before the list loads. */
function couponOptions(campaigns, initial) {
  const option = (c) => ({
    key: campaignKey(c.seller_id, c.campaign_id, 'coupon'),
    text: `${c.name || `Campaña ${c.campaign_id}`} · ${c.tienda || 'Sin tienda'}`,
  });
  const options = campaigns.map(option);
  if (initial.channel !== 'coupon' || initial.campaign_id == null) return options;
  const key = campaignKey(initial.advertiser_id, initial.campaign_id, 'coupon');
  if (options.some((o) => o.key === key)) return options;
  return [{ key, text: `${initial.campaign_name || `Campaña ${initial.campaign_id}`}` }, ...options];
}

/**
 * The Display choices: per advertiser, its whole account first and then its campaigns. The advertiser is named as the
 * Product Ads campaigns name it (the Display catalog carries no name). An edited aporte's choice stays listed even
 * before (or without) the catalog.
 */
function displayOptions(catalog, productAdsCampaigns, initial) {
  const names = new Map(productAdsCampaigns.map((c) => [c.advertiser_id, c.advertiser_name]));
  // One text for a choice, whether it comes from the catalog or from the edited aporte.
  const option = (advertiserId, campaignId, campaignName, advertiserName = names.get(advertiserId)) => {
    const account = advertiserLabel({ advertiser_id: advertiserId, advertiser_name: advertiserName });
    const text =
      campaignId == null
        ? `Toda la cuenta Display · ${account}`
        : `${campaignName || `Campaña ${campaignId}`} · ${campaignId} · ${account}`;
    return { key: campaignKey(advertiserId, campaignId, 'display'), text };
  };
  const options = [...new Set(catalog.map((c) => c.advertiser_id))].flatMap((advertiserId) => [
    option(advertiserId, null),
    ...catalog.filter((c) => c.advertiser_id === advertiserId).map((c) => option(advertiserId, c.campaign_id, c.name)),
  ]);
  if (initial.channel !== 'display') return options;
  const current = option(
    initial.advertiser_id,
    initial.campaign_id,
    initial.campaign_name,
    initial.advertiser_name || names.get(initial.advertiser_id),
  );
  return options.some((o) => o.key === current.key) ? options : [current, ...options];
}

/** The preview's request: a whole Display account sends no `campaign_id`, which is how the query says "all". */
function previewParams(body) {
  if (body.campaign_id != null) return body;
  const { campaign_id: _wholeAccount, ...rest } = body;
  return rest;
}

const AMOUNT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 2 });

/**
 * The typed amount -> the form's value ("500000.5"). With a comma it is es-AR ("1.500.000,5": dots group thousands);
 * without one, a single dot followed by at most two digits is a decimal point ("1500.50", "12.5"), and any other dot
 * groups thousands ("1.500", "1.500.000"). A decimal point is never dropped, so an amount never grows by 100.
 */
function amountOf(typed) {
  const text = typed.trim();
  if (text.includes(',')) return text.replace(/\./g, '').replace(',', '.');
  if (/^\d*\.\d{0,2}$/.test(text)) return text;
  return text.replace(/\./g, '');
}

/** The value as es-AR shows it ("500.000,5") while the field is not being edited. */
const shownAmount = (value) => (value !== '' && Number.isFinite(Number(value)) ? AMOUNT.format(Number(value)) : value);

/**
 * `initial`: the contribution to start from (see `initialForm`); with an `id` it is an edit, and an edit cannot
 * change campaign. `campaigns`: the page's campaigns, the choices of "Campaña". `submit(body)`: sends the body and
 * resolves when saved. `lockCampaign`: the channel and campaign come from where the form was opened (a coupon
 * campaign's "Cargar aporte") and cannot change.
 */
export default function AportesAdsMLForm({ title, initial, campaigns, submit, onClose, onSaved, lockCampaign = false }) {
  const [form, setForm] = useState(() => initialForm(initial));
  const [formError, setFormError] = useState(null);
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState(null);
  const latestPreview = useRef(0);
  const { marcas, failed: marcasFailed } = useMarcas(initial.brand || '');
  const onDisplay = form.channel === 'display';
  const displayCatalog = useDisplayCampaigns(onDisplay);
  const onCoupon = form.channel === 'coupon';
  const couponCatalog = useCouponCampaigns(onCoupon);
  const editing = initial.id != null;
  const locked = editing || lockCampaign;
  // The coupon campaign list needs ml_ads.ver_cupones: without it the Cupón channel is not offered, unless it is
  // already the aporte's (editing one, or opened from the campaigns table).
  const { tienePermiso } = usePermisos();
  const channels =
    tienePermiso('ml_ads.ver_cupones') || initial.channel === 'coupon'
      ? CHANNELS
      : CHANNELS.filter((c) => c.value !== 'coupon');
  // The amount as typed while the field has focus (null otherwise, when it shows es-AR grouping).
  const [amountText, setAmountText] = useState(null);
  // The backend rejected a save on `value`: it is the over-spend rule, even if the preview never answered.
  const [rejectedOverSpend, setRejectedOverSpend] = useState(false);

  // A confirmation (or a backend rejection) holds only for the inputs it was given on (`RESETS_OVER_SPEND`).
  const update = (key, value) => {
    const resets = RESETS_OVER_SPEND.has(key);
    setForm((f) => ({ ...f, [key]: value, ...(resets ? { confirmOverSpend: false } : {}) }));
    if (resets) setRejectedOverSpend(false);
  };
  // Another channel is another campaign: it drops the campaign and, like any campaign change, the over-spend answer.
  const changeChannel = (channel) => {
    setForm((f) => ({ ...f, channel, campaign: '', confirmOverSpend: false }));
    setRejectedOverSpend(false);
  };
  const set = (key) => (e) => update(key, e.target.value);
  const toggle = (key) => (e) => update(key, e.target.checked);
  const body = validate(form, { previewing: true }) === null ? JSON.stringify(payloadOf(form)) : null;
  const overSpend = fullAmount(form) && (preview?.over_spend === true || rejectedOverSpend);
  const pastData = preview?.data_through && form.dateTo > preview.data_through ? preview.data_through : null;

  useEffect(() => {
    const request = ++latestPreview.current;
    setPreview(null);
    if (!body) return undefined;
    const timer = setTimeout(async () => {
      try {
        const { data } = await api.get('/ml-ads/contributions/preview', { params: previewParams(JSON.parse(body)) });
        if (request === latestPreview.current) setPreview(data);
      } catch {
        // Only the line is lost; saving still reports its own errors.
      }
    }, PREVIEW_DELAY_MS);
    return () => clearTimeout(timer);
  }, [body]);

  const handleSave = async (e) => {
    e.preventDefault();
    const invalid = validate(form) || (overSpend && !form.confirmOverSpend ? `Confirmá que el aporte supera el costo de ${overSpendTarget(form)} en el rango.` : null);
    if (invalid) {
      setFormError(invalid);
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      const confirmed = overSpend && form.confirmOverSpend;
      await submit(confirmed ? { ...payloadOf(form), confirm_over_spend: true } : payloadOf(form));
      onSaved();
    } catch (err) {
      const rejectedOnValue = err?.response?.status === 422 && err.response.data?.error?.field === 'value';
      if (rejectedOnValue && fullAmount(form)) setRejectedOverSpend(true);
      setFormError(apiErrorMessage(err, 'No se pudo guardar el aporte'));
      setSaving(false);
    }
  };

  const percentage = form.kind === 'percentage';

  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      title={title}
      subtitle={
        onCoupon
          ? 'El aporte se descuenta del costo del cupón en Métricas ML.'
          : 'El aporte se descuenta del costo de Ads en Métricas ML.'
      }
      size="md"
      footer={
        <div className={styles.modalFooter}>
          <button type="button" className={styles.btnSecondary} onClick={onClose}>
            Cancelar
          </button>
          <button type="submit" form="aporte-ads-form" className={styles.btnPrimary} disabled={saving}>
            {saving ? 'Guardando...' : 'Guardar aporte'}
          </button>
        </div>
      }
    >
      <form id="aporte-ads-form" className={styles.form} onSubmit={handleSave} noValidate>
        {formError && (
          <div className={styles.alertError} role="alert">
            <AlertTriangle size={16} /> {formError}
          </div>
        )}
        <label className={styles.field} htmlFor="aporte-marca">
          <span className={styles.label}>Marca</span>
          <select id="aporte-marca" className={styles.input} value={form.brand} onChange={set('brand')}>
            <option value="">Elegí una marca</option>
            {marcas.map((marca) => (
              <option key={marca} value={marca}>
                {marca}
              </option>
            ))}
          </select>
          {marcasFailed && (
            <span className={styles.fieldError} role="alert">
              No se pudo cargar la lista de marcas. Cerrá el formulario y volvé a abrirlo.
            </span>
          )}
        </label>
        <div className={styles.field}>
          <span className={styles.label}>Canal</span>
          <SegmentedControl
            label="Canal"
            options={channels}
            value={form.channel}
            onChange={changeChannel}
            disabled={locked}
          />
        </div>

        <div className={styles.field}>
          <label className={styles.label} htmlFor="aporte-campana">
            {onDisplay ? 'Campaña de Display' : onCoupon ? 'Campaña de cupón' : 'Campaña'}
          </label>
          <select
            id="aporte-campana"
            className={styles.input}
            value={form.campaign}
            onChange={set('campaign')}
            disabled={locked}
            aria-describedby={onDisplay && wholeAccount(form.campaign) ? 'aporte-campana-hint' : undefined}
          >
            <option value="">Elegí una campaña</option>
            {onDisplay || onCoupon
              ? (onDisplay
                  ? displayOptions(displayCatalog.campaigns, campaigns, initial)
                  : couponOptions(couponCatalog.campaigns, initial)
                ).map((option) => (
                  <option key={option.key} value={option.key}>
                    {option.text}
                  </option>
                ))
              : campaigns.map((c) => (
                  <option key={campaignKey(c.advertiser_id, c.campaign_id)} value={campaignKey(c.advertiser_id, c.campaign_id)}>
                    {c.name || `Campaña ${c.campaign_id}`} · {c.campaign_id} · {c.advertiser_name || c.advertiser_id}
                  </option>
                ))}
          </select>
          {onDisplay && wholeAccount(form.campaign) && (
            <span id="aporte-campana-hint" className={styles.hint}>
              Toda la cuenta: el aporte cubre todas las campañas de Display del anunciante en el rango.
            </span>
          )}
          {onCoupon && couponCatalog.failed && (
            <span className={styles.fieldError} role="alert">
              No se pudo cargar la lista de campañas de cupón. Cerrá el formulario y volvé a abrirlo.
            </span>
          )}
          {onDisplay && displayCatalog.failed && (
            <span className={styles.fieldError}>
              <span role="alert">No se pudo cargar la lista de campañas de Display.</span>{' '}
              <button type="button" className={styles.retry} onClick={displayCatalog.retry}>
                Reintentar
              </button>
            </span>
          )}
        </div>

        <div className={styles.field}>
          <span className={styles.label}>Tipo de aporte</span>
          <SegmentedControl
            label="Tipo de aporte"
            options={kindsOf(form.channel)}
            value={form.kind}
            onChange={(kind) => update('kind', kind)}
          />
        </div>

        <label className={styles.field} htmlFor="aporte-valor">
          <span className={styles.label}>{percentage ? 'Porcentaje' : 'Monto'}</span>
          <span className={styles.amountBox}>
            {!percentage && <span className={styles.affix}>$</span>}
            <input
              id="aporte-valor"
              aria-label={percentage ? 'Porcentaje' : 'Monto'}
              type="text"
              inputMode="decimal"
              autoComplete="off"
              className={styles.amountBare}
              value={amountText ?? shownAmount(form.value)}
              onFocus={() => setAmountText(form.value.replace('.', ','))}
              onBlur={() => setAmountText(null)}
              onChange={(e) => {
                setAmountText(e.target.value);
                update('value', amountOf(e.target.value));
              }}
            />
            {percentage && <span className={styles.affix}>%</span>}
          </span>
        </label>

        {!percentage && (
          <div className={styles.check}>
            <input
              id="aporte-iva"
              type="checkbox"
              aria-describedby="aporte-iva-hint"
              checked={form.ivaIncluded}
              onChange={toggle('ivaIncluded')}
            />
            <label htmlFor="aporte-iva">El monto incluye IVA</label>
            <span id="aporte-iva-hint" className={styles.checkHint}>
              Se guarda sin IVA, como el costo de Ads.
            </span>
          </div>
        )}

        {!percentage && (
          <fieldset className={styles.settlement}>
            <legend className={styles.label}>Cómo se liquida</legend>
            {SETTLEMENTS.map((option) => (
              <label
                key={option.value}
                className={`${styles.optionCard} ${form.settlement === option.value ? styles.optionCardActive : ''}`}
              >
                <input
                  type="radio"
                  name="settlement"
                  aria-label={option.title}
                  value={option.value}
                  checked={form.settlement === option.value}
                  onChange={set('settlement')}
                />
                <span className={styles.optionTitle}>{option.title}</span>
                <span className={styles.optionText}>{option.text}</span>
              </label>
            ))}
          </fieldset>
        )}

        <div className={styles.field}>
          <span className={styles.label}>Rango de fechas</span>
          <div className={styles.dates}>
            <label className={styles.dateField} htmlFor="aporte-desde">
              <span>Desde</span>
              <input id="aporte-desde" type="date" className={styles.input} value={form.dateFrom} onChange={set('dateFrom')} />
            </label>
            <label className={styles.dateField} htmlFor="aporte-hasta">
              <span>Hasta</span>
              <input id="aporte-hasta" type="date" className={styles.input} value={form.dateTo} onChange={set('dateTo')} />
            </label>
          </div>
        </div>

        {preview && onDisplay && (
          <p className={styles.previewLine}>
            En el rango, Display gastó <strong className={styles.money}>{formatSignedMoney(preview.spend)}</strong>; este
            aporte cubre <span className={`${styles.money} ${styles.covered}`}>{formatSignedMoney(preview.counted)}</span>.
          </p>
        )}

        {preview && !onDisplay && (
          <dl className={styles.preview} aria-label="Lo que cubre el aporte">
            <dt>{onCoupon ? 'Costo del cupón en el rango' : 'Costo de la campaña en el rango'}</dt>
            <dd>{formatSignedMoney(preview.spend)}</dd>
            <dt>Aporte que cuenta</dt>
            <dd>{formatSignedMoney(preview.counted)}</dd>
            <dt>Neto</dt>
            <dd>{formatSignedMoney(preview.net)}</dd>
          </dl>
        )}

        {pastData && (
          <p className={styles.warning} role="status">
            {`Hay datos de Ads hasta el ${formatDate(pastData)}: lo que cae después todavía no se cargó y el aporte va a cambiar cuando llegue.`}
          </p>
        )}

        {overSpend && (
          <div className={`${styles.check} ${styles.warning}`}>
            <input
              id="aporte-confirmar"
              type="checkbox"
              aria-describedby="aporte-confirmar-hint"
              checked={form.confirmOverSpend}
              onChange={toggle('confirmOverSpend')}
            />
            <label htmlFor="aporte-confirmar">Confirmo que el aporte supera el costo de {overSpendTarget(form)} en el rango</label>
            <span id="aporte-confirmar-hint" className={styles.checkHint}>
              El neto queda negativo: Métricas ML suma la diferencia.
            </span>
          </div>
        )}

        <label className={styles.field} htmlFor="aporte-nota">
          <span className={styles.label}>Nota (opcional)</span>
          <textarea
            id="aporte-nota"
            maxLength={1000}
            rows={2}
            className={styles.input}
            placeholder="Ej.: acuerdo comercial Q4 con Epson"
            value={form.note}
            onChange={set('note')}
          />
        </label>
      </form>
    </ModalTesla>
  );
}
