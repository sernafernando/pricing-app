import { Fragment } from 'react';
import {
  AlertTriangle,
  Boxes,
  Coins,
  Hourglass,
  PieChart,
  ReceiptText,
  ShoppingBag,
  Wallet,
} from 'lucide-react';
import Sparkline from './Sparkline';
import { formatSignedMoney, markupTone, moneyTone } from '../../utils/ventasMlTone';
import { deltaTone, formatDeltaPct, formatDeltaPp, formatPct, formatRatio, formatUnits } from '../../utils/metricasMlFormat';
import { originalAmount } from '../../utils/metricasMlAds';
import { TP_MARKUP_HINT, tpCellState, tpIncompleteTitle } from '../../utils/metricasMlTp';
import { sellOutEstimatedTitle, sellOutPendingTitle } from '../../utils/metricasMlSell';
import { COSTO_LABELS, formatPorTipo } from '../../utils/metricasMlCanal';
import { ivaLabel } from '../../utils/metricasMlIva';
import { kpiHeadlines } from './kpiHeadlines';
import { metricasKpiOptions, nounOf } from './metricasKpiOptions';
import styles from './MetricasKpiStrip.module.css';

/**
 * The board's six "ticker" cards (tablero.png): units, gross, Total Gauss,
 * markup, rows with sales and ageing -- each with its change against the
 * comparison period and a sparkline of the period, all over the WHOLE
 * filtered set (never the page). Without the margin permission the two
 * margin cards say so instead of showing a number.
 */
function DeltaChip({ value, format }) {
  const tone = deltaTone(value);
  if (!tone) return null;
  return (
    <span className={styles.delta} data-tone={tone}>
      {format(value)}
    </span>
  );
}

/** One card of the strip (also the Auditoría's: its KPIs are drawn with the same cards). */
export function Card({ label, icon, children }) {
  const Icon = icon;
  return (
    <div className={styles.card}>
      <div className={styles.label}>
        <span>{label}</span>
        <Icon size={14} aria-hidden="true" />
      </div>
      {children}
    </div>
  );
}

/** Marks a figure the ads were subtracted from, and shows what it was before. */
function Adjusted({ original }) {
  return (
    <>
      <span className={styles.adjusted}>Ajustado</span>
      {original !== null && original !== undefined && (
        <span className={styles.original}>
          Original: <s data-money>{formatSignedMoney(original)}</s>
        </span>
      )}
    </>
  );
}

const pctOf = (part, whole) => (whole ? (part / whole) * 100 : null);

/** canal=todo: one figure per channel under the card's total (`kpis.por_canal`, mockup 1). */
export function Split({ lines }) {
  return (
    <div className={styles.split}>
      {lines.map(([label, value]) => (
        <div key={label} className={styles.splitLine} data-split>
          <span>{label}</span>
          <strong data-money>{value}</strong>
        </div>
      ))}
    </div>
  );
}

/** A labelled figure on one line ("con Costo: $ X"), kept whole like "Ticket promedio". */
function FigureLine({ label, children }) {
  return (
    <span className={`${styles.subtitle} ${styles.sellLine}`}>
      <span>{label}</span>{' '}
      <span className={styles.sellValue}>
        <strong data-money>{children}</strong>
      </span>
    </span>
  );
}

/** "Costos TP" on: the known Total TP of the TP store group's operations, never 0 when unknown, and how many
 * of their lines lack a TP cost. With `onSinCosto` (sin-costo-filtro) that count is a toggle: it filters the board
 * on exactly those lines (the "Sin costo" alert), pressed while the filter is on. `headline`: with the TP store's coupon
 * aportes first, the figure without them small. It never adds the sell out: `sinSo` says so when Total Gauss does, so the
 * two cards do not read as a contradiction when every sale is the TP store's. */
function TotalTpCard({ tp, headline, tpSolo = false, sinSo = false, costo = null, onSinCosto = null, sinCostoActive = false }) {
  const { known, incompletos, kind } = tpCellState(tp.value, tp.incompletos);
  return (
    <Card label={tpSolo ? 'Total' : 'Total TP'} icon={Coins}>
      <div className={styles.valueRow}>
        <span
          className={`${styles.value} ${known ? styles[`money_${moneyTone(headline.value)}`] || '' : styles.unknown}`}
          data-money
          data-kpi-value
        >
          {known ? formatSignedMoney(headline.value) : '—'}
        </span>
        {kind === 'incomplete' && <span className={styles.unknownHint}>incompleto</span>}
      </div>
      {known && (headline.mark || sinSo) && (
        <span className={styles.conSo} data-testid="kpi-total-tp-con">
          {headline.mark && <span className={styles.conSoTag}>{headline.mark}</span>}
          {sinSo && <span className={styles.subtitle}>Sin SO</span>}
        </span>
      )}
      {known && headline.plain && (
        <SmallFigure label={headline.plain.label} value={formatSignedMoney(headline.plain.value)} testId="kpi-total-tp-sin-aportes" />
      )}
      {/* `tplink.solo` only (`kpis.costo_tp`): the period's TP cost, the one the Total and Markup use. */}
      {tpSolo && costo != null && <FigureLine label="Costo">{formatSignedMoney(costo)}</FigureLine>}
      <div className={styles.adjustedRow}>
        {incompletos > 0 && onSinCosto ? (
          <button
            type="button"
            className={`${styles.warn} ${styles.warnToggle}`}
            title={tpIncompleteTitle(incompletos, tpSolo)}
            aria-pressed={sinCostoActive}
            onClick={onSinCosto}
          >
            <AlertTriangle size={12} aria-hidden="true" />
            {formatUnits(incompletos)} {tpSolo ? 'sin costo' : 'sin costo TP'}
          </button>
        ) : incompletos > 0 ? (
          <span className={styles.warn} title={tpIncompleteTitle(incompletos, tpSolo)}>
            <AlertTriangle size={12} aria-hidden="true" />
            {formatUnits(incompletos)} {tpSolo ? 'sin costo' : 'sin costo TP'}
          </span>
        ) : (
          (!tpSolo || kind === 'none') && (
            <span className={styles.subtitle}>
              {tpSolo ? 'Sin ventas' : kind === 'none' ? 'Sin ventas de la tienda TP-Link' : 'Tienda TP-Link'}
            </span>
          )
        )}
      </div>
    </Card>
  );
}

/** The sell out's caveats next to a figure that adds it: the sales left out for want of a rate, and the ones
 * added on a rate that is still an estimate ("≈ n", like the rows). */
function SellOutFlags({ pendientes = 0, estimados = 0 }) {
  return (
    <>
      {pendientes > 0 && (
        <span className={styles.warn} title={sellOutPendingTitle(pendientes)}>
          <AlertTriangle size={12} aria-hidden="true" />
          {formatUnits(pendientes)}
        </span>
      )}
      {estimados > 0 && (
        <span className={styles.estimatedHint} title={sellOutEstimatedTitle(estimados)}>
          ≈ {formatUnits(estimados)}
        </span>
      )}
    </>
  );
}

/** One of the figures that go small under the big one: its label, the amount kept whole, and what goes next to it. */
function SmallFigure({ label, value, testId, children = null }) {
  return (
    // The figure wraps as a whole under the label in a narrow card, never mid-amount.
    <span className={`${styles.subtitle} ${styles.sellLine}`} data-testid={testId}>
      <span>{label}:</span>{' '}
      <span className={styles.sellValue}>
        <strong data-money>{value}</strong>
        {children}
      </span>
    </span>
  );
}

/** The period's sell out, small beside the figure that adds it (owner 30/12), neutral because it is an amount and not a
 * variation, with its caveats (sales left out for want of a rate, estimated rates). None while it is 0: with only pending
 * sales the caveat says it, never a "$ 0". */
function SellOutNote({ sell }) {
  const { sell_out: sellOut, sell_out_pendientes: pendientes = 0, sell_out_estimados: estimados = 0 } = sell;
  return (
    <>
      {sellOut ? (
        <span className={styles.soAmount} title="Sell out del período" data-money data-testid="kpi-sell-out">
          {formatSignedMoney(sellOut)}
        </span>
      ) : null}
      {(pendientes > 0 || estimados > 0) && (
        <span className={styles.sellFlags}>
          <SellOutFlags pendientes={pendientes} estimados={estimados} />
        </span>
      )}
    </>
  );
}

/** A margin card's figures (`headlineOf`): the big one with its mark and the small ones. A change is always next to the
 * figure it compares: the coupons' one (`couponsDelta`) by the big figure, the plain one (`plainDelta`) by the plain
 * figure, wherever it goes. `sell`: Total Gauss tells the period's sell out next to the figure "c/ SO". */
function MarginFigures({ headline, format, toneClass, plainDelta, couponsDelta, sell = null }) {
  const { value, mark, coupons, withSellOut, plain } = headline;
  const note = sell && <SellOutNote sell={sell} />;
  return (
    <>
      <div className={styles.valueRow}>
        <span className={`${styles.value} ${toneClass(value)}`} data-money data-kpi-value>
          {format(value)}
        </span>
        {mark ? (
          <span className={styles.conSo} data-testid="kpi-con-sell-out">
            <span className={styles.conSoTag}>{mark}</span>
            {coupons ? couponsDelta : note}
          </span>
        ) : (
          plainDelta
        )}
      </div>
      {withSellOut != null && (
        <SmallFigure label="c/ SO" value={format(withSellOut)} testId="kpi-solo-sell-out">
          {note}
        </SmallFigure>
      )}
      {plain && (
        <SmallFigure label={plain.label} value={format(plain.value)} testId="kpi-sin-sell-out">
          {!coupons && plainDelta}
        </SmallFigure>
      )}
    </>
  );
}

/** The period's coupons (owner 30/12: "dejá solo aportes y lo que cubrimos nosotros ahí"): what the brands pay and what
 * no aporte covers ("si es negativo no aporta..."). The total and the markup with them are the big figures of their own
 * cards. That last one is told, never taken off again: Total Gauss already has it. Each only with an amount. */
function CuponesCard({ cupones }) {
  const { cupon_aportes: aportes, a_cargo_nuestro: aCargo } = cupones;
  const figures = [
    aportes > 0 && ['Aportes', aportes, 'kpi-aportes-cupones'],
    aCargo > 0 && ['A cargo nuestro', -aCargo, 'kpi-a-cargo-cupones'],
  ].filter(Boolean);
  return (
    <Card label="Cupones" icon={Coins}>
      <div className={styles.couponFigures}>
        {figures.map(([label, value, testId]) => (
          <div key={testId} className={styles.couponFigure} data-testid={testId}>
            <span className={styles.subtitle}>{label}</span>
            <span className={styles.value} data-money>
              {formatSignedMoney(value)}
            </span>
          </div>
        ))}
      </div>
    </Card>
  );
}

/** `tpSolo`: a `tplink.solo` user's board, which has no Total Gauss (the key is absent) and carries Markup TP.
 * `isVisible(id)` leaves out the cards the viewer hid; with none left there is no row at all. */
/**
 * `canal` (vpf-metricas-canal-fe): `todo` splits units, gross, Total Gauss and markup into ML and Por fuera
 * (`kpis.por_canal`); `fuera` reads the PDF's documents, the Venta, the other cost (`costo` is the chosen one) and
 * the sin producto lines (`kpis.fuera`). Neither draws the daily sparklines (approved mockups). Por fuera's Venta
 * figures are the ones `conIva` says (the page puts them in `kpis`, `ivaView`): its words follow it.
 */
export default function MetricasKpiStrip({
  kpis,
  canSeeMargin,
  groupBy,
  loading,
  tpSolo = false,
  isVisible = () => true,
  canal = 'ml',
  costo = 'costo_d',
  conIva = false,
  onSinCosto = null,
  sinCostoActive = false,
}) {
  if (!kpis) return <div className={styles.cards} aria-busy={loading} />;
  const noun = nounOf(groupBy);
  // The ageing buckets count PRODUCTS (or publications) even in the grouped view.
  const short = groupBy === 'publication' ? 'pub' : 'prod';
  const { units, gross, total_gauss: tg, markup, rows_with_sales: withSales, ageing, ads } = kpis;
  // Operations (audit B1a): packs or lone orders with a sale; no profit permission needed.
  const { operations, ticket, units_per_sale: perSale } = kpis;
  // `kpis.total_tp` exists only while the board shows the TP costs (and only with the profit view).
  const tp = canSeeMargin ? (kpis.total_tp ?? null) : null;
  // `kpis.sell_in_out` exists only with the profit view (never for `tplink.solo`).
  const sell = canSeeMargin ? (kpis.sell_in_out ?? null) : null;
  const { cupones, total: totalHeadline, markup: markupHeadline, totalTp: totalTpHeadline } = kpiHeadlines(kpis, canSeeMargin);
  const ageingTotal = ageing.up_to_30 + ageing.from_31_to_60 + ageing.over_60;
  const activePct = pctOf(withSales.value, withSales.of_total);
  const todo = canal === 'todo';
  const fuera = canal === 'fuera' ? (kpis.fuera ?? null) : null;
  const porCanal = todo ? (kpis.por_canal ?? null) : null;
  const sparks = canal === 'ml';
  const costoLabel = COSTO_LABELS[costo] ?? COSTO_LABELS.costo_d;
  const otro = fuera?.otro_costo ?? null;
  const otroLabel = `con ${COSTO_LABELS[otro?.costo] ?? ''}:`;
  const sinProducto = fuera?.sin_producto ?? null;

  const cards = {
    units: () => (
      <Card label="Unidades vendidas" icon={ShoppingBag}>
        <div className={styles.valueRow}>
          <span className={styles.value} data-kpi-value>
            {formatUnits(units.value)}
          </span>
          <DeltaChip value={units.delta_pct} format={formatDeltaPct} />
        </div>
        {porCanal && (
          <Split
            lines={[
              ['ML', formatUnits(porCanal.ml?.units)],
              ['Por fuera', formatUnits(porCanal.fuera?.units)],
            ]}
          />
        )}
        {fuera && (
          <>
            <span className={styles.subtitle}>{formatUnits(fuera.comprobantes)} comprobantes</span>
            {fuera.por_tipo?.length > 0 && <span className={styles.subtitle}>{formatPorTipo(fuera.por_tipo)}</span>}
          </>
        )}
        {operations && !fuera && (
          <span className={styles.subtitle}>
            {formatUnits(operations.value)} operaciones{perSale?.value != null && ` · ${formatRatio(perSale.value)} por venta`}
          </span>
        )}
        {sparks && <Sparkline values={units.series} width={200} height={22} tone={deltaTone(units.delta_pct)} className={styles.spark} label="Unidades por día" />}
      </Card>
    ),
    gross: () => (
      <Card label={fuera ? 'Facturado' : 'Facturado bruto'} icon={ReceiptText}>
        <div className={styles.valueRow}>
          <span className={styles.value} data-money data-kpi-value>{formatSignedMoney(gross.value)}</span>
          <DeltaChip value={gross.delta_pct} format={formatDeltaPct} />
        </div>
        {porCanal && (
          <Split
            lines={[
              ['ML', formatSignedMoney(porCanal.ml?.gross)],
              ['Por fuera', formatSignedMoney(porCanal.fuera?.gross)],
            ]}
          />
        )}
        {/* Without VAT by default, with it on "Con IVA" (metricas-fuera-iva); the cheque surcharge never enters it. */}
        {fuera && <span className={styles.subtitle}>{ivaLabel(conIva)} · sin recargo cheque</span>}
        {ticket && !porCanal && (
          // Same line layout as "C/ SO": label, then the amount kept whole on one line.
          <span className={`${styles.subtitle} ${styles.sellLine}`}>
            <span>Ticket promedio:</span>{' '}
            <span className={styles.sellValue}>
              <strong data-money>{ticket.value == null ? '—' : formatSignedMoney(ticket.value)}</strong>
            </span>
          </span>
        )}
        {sparks && <Sparkline values={gross.series} width={200} height={22} tone={deltaTone(gross.delta_pct)} className={styles.spark} label="Facturado por día" />}
      </Card>
    ),
    total_gauss: () => (
      <Card label="Total Gauss" icon={Wallet}>
        {canSeeMargin ? (
          <>
            <MarginFigures
              headline={totalHeadline}
              format={formatSignedMoney}
              toneClass={(value) => styles[`money_${moneyTone(value)}`] || ''}
              plainDelta={<DeltaChip value={tg.delta_pct} format={formatDeltaPct} />}
              couponsDelta={<DeltaChip value={cupones?.total_gauss_delta_pct} format={formatDeltaPct} />}
              sell={sell}
            />
            {ads && (
              <div className={styles.adjustedRow}>
                <Adjusted original={originalAmount(tg.value, ads.subtracted_total)} />
              </div>
            )}
            {porCanal && (
              <>
                <Split
                  lines={[
                    ['ML', formatSignedMoney(porCanal.ml?.margin)],
                    ['Por fuera', formatSignedMoney(porCanal.fuera?.margin)],
                  ]}
                />
                <span className={styles.subtitle}>ML neto de comisión y envío</span>
              </>
            )}
            {fuera && (
              <>
                <span className={styles.subtitle}>venta − {costoLabel}</span>
                {otro?.margin != null && <FigureLine label={otroLabel}>{formatSignedMoney(otro.margin)}</FigureLine>}
              </>
            )}
            {sparks && <Sparkline values={tg.series} width={200} height={22} tone={deltaTone(tg.delta_pct)} className={styles.spark} label="Total Gauss por día" />}
          </>
        ) : (
          <span className={styles.locked}>Sin permiso para ver ganancia</span>
        )}
      </Card>
    ),
    total_tp: () => (
      <TotalTpCard
        tp={tp}
        tpSolo={tpSolo}
        headline={totalTpHeadline}
        sinSo={!tpSolo && sell?.total_gauss != null}
        costo={kpis.costo_tp ?? null}
        onSinCosto={onSinCosto}
        sinCostoActive={sinCostoActive}
      />
    ),
    markup: () => (
      <Card label={tpSolo ? 'Markup' : 'Markup promedio'} icon={PieChart}>
        {canSeeMargin ? (
          <>
            <MarginFigures
              headline={markupHeadline}
              format={formatPct}
              toneClass={(value) => styles[`markup_${markupTone(value)}`] || ''}
              plainDelta={<DeltaChip value={markup.delta_pp} format={formatDeltaPp} />}
              couponsDelta={<DeltaChip value={cupones?.markup_delta_pp} format={formatDeltaPp} />}
            />
            {ads && (
              <div className={styles.adjustedRow}>
                <Adjusted />
              </div>
            )}
            {tp && !tpSolo && <span className={styles.subtitle}>{TP_MARKUP_HINT}</span>}
            {porCanal && (
              <Split
                lines={[
                  ['ML', formatPct(porCanal.ml?.markup_pct)],
                  [`Por fuera (${costoLabel})`, formatPct(porCanal.fuera?.markup_pct)],
                ]}
              />
            )}
            {fuera && (
              <>
                <span className={styles.subtitle}>con {costoLabel}</span>
                {otro?.markup_pct != null && <FigureLine label={otroLabel}>{formatPct(otro.markup_pct)}</FigureLine>}
              </>
            )}
            {sparks && <Sparkline values={markup.series} width={200} height={22} tone={deltaTone(markup.delta_pp)} className={styles.spark} label="Markup por día" />}
          </>
        ) : (
          <span className={styles.locked}>Sin permiso para ver ganancia</span>
        )}
      </Card>
    ),
    cupones: () => <CuponesCard cupones={cupones} />,
    rows_with_sales: () => (
      <Card label={`${noun} con ventas`} icon={Boxes}>
        <div className={styles.valueRow}>
          <span className={styles.value} data-kpi-value>
            {formatUnits(withSales.value)} <span className={styles.of}>/ {formatUnits(withSales.of_total)}</span>
          </span>
          {activePct !== null && <span className={styles.note}>{formatPct(activePct)} activo</span>}
        </div>
        {sinProducto?.lineas > 0 && (
          <FigureLine label={`+ ${formatUnits(sinProducto.lineas)} líneas sin producto (${ivaLabel(conIva)}):`}>{formatSignedMoney(sinProducto.monto)}</FigureLine>
        )}
        <div className={styles.bar} aria-hidden="true">
          <span className={styles.barFill} style={{ width: `${activePct ?? 0}%` }} />
        </div>
      </Card>
    ),
    ageing: () => (
      <Card label="Ageing promedio" icon={Hourglass}>
        <div className={styles.valueRow}>
          <span className={styles.value} data-kpi-value>
            {ageing.avg_days === null ? '—' : `${formatUnits(Math.round(ageing.avg_days))} días`}
          </span>
          {ageing.over_60 > 0 && (
            <span className={styles.warn}>
              <AlertTriangle size={12} aria-hidden="true" />
              {formatUnits(ageing.over_60)} {short} &gt; 60d
            </span>
          )}
        </div>
        <div className={styles.bar} aria-hidden="true">
          {ageingTotal > 0 && (
            <>
              <span className={styles.segGood} style={{ width: `${pctOf(ageing.up_to_30, ageingTotal)}%` }} />
              <span className={styles.segLow} style={{ width: `${pctOf(ageing.from_31_to_60, ageingTotal)}%` }} />
              <span className={styles.segBad} style={{ width: `${pctOf(ageing.over_60, ageingTotal)}%` }} />
            </>
          )}
        </div>
      </Card>
    ),
  };
  // The ads block is not a card of this row (`AdsKpiBlock`); the page asks `isVisible('ads')` itself.
  const shown = metricasKpiOptions(kpis, { canSeeMargin, groupBy, tpSolo }).filter(({ id }) => cards[id] && isVisible(id));
  if (shown.length === 0) return null;

  return (
    <section
      className={styles.cards}
      aria-label="Indicadores del período"
      aria-busy={loading}
      data-canal={canal === 'ml' ? undefined : canal}
      style={{ '--kpi-count': shown.length, '--kpi-half': Math.ceil(shown.length / 2) }}
    >
      {shown.map(({ id }) => (
        <Fragment key={id}>{cards[id]()}</Fragment>
      ))}
    </section>
  );
}
