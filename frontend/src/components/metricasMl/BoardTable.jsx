import { useRef } from 'react';
import { AlertTriangle, ArrowDown, ArrowUp, ChevronDown, ChevronRight, CornerDownRight, Layers, Package } from 'lucide-react';
import Sparkline from './Sparkline';
import ListingKindBadge from '../publicacionesMl/ListingKindBadge';
import { listingKindLabel } from '../publicacionesMl/listingKindLabels';
import { formatSignedMoney, markupTone, moneyTone } from '../../utils/ventasMlTone';
import {
  ageingTone,
  deltaTone,
  formatAgeing,
  formatDeltaPp,
  formatLastSale,
  formatPct,
  formatUnits,
  publicationDescriptor,
  weeklySums,
} from '../../utils/metricasMlFormat';
import { COLUMN_GROUPS, VENTANA_ROTACION_CELDA } from './metricasMlColumns';
import { LEVEL_LABELS, LEVEL_NOUNS, nodeId } from '../../utils/metricasMlLevels';
import { ADS_ROW_BADGES, adsRowKind } from '../../utils/metricasMlAds';
import { tpCellState, tpIncompleteTitle } from '../../utils/metricasMlTp';
import { sellOutEstimatedTitle, sellOutPendingTitle } from '../../utils/metricasMlSell';
import { ROW_CANAL_LABELS, isSinProducto } from '../../utils/metricasMlCanal';
import { useVirtualRows } from '../kit/useVirtualRows';
import { ResizeGrip } from '../kit/TableShell';
import CostoSiCell from '../CostoSiCell';
import { formatAmount } from '../../utils/ventasMlFormat';
import { TpCostPeriodCell, TpCostUnitCell } from './tpCostCells';
import { CoverageCell, RotationCell } from './auditoria/rotationCells';
import { productoDeFila } from './useBoardRotacion';
import styles from './BoardTable.module.css';

const rowKey = (row) => row.key;

/**
 * The Métricas ML "watchlist" table (tablero.png): grouped headers, one row
 * per product (or publication), expandable publication sub-rows, inline
 * sparklines. Purely presentational: the page owns the data, the expanded
 * set and the sort; this renders the columns the page says are visible
 * (`columns`, the user's saved layout: shown columns and their widths).
 *
 * Layout promises (pinned by the visual suite): the table scrolls on BOTH
 * axes INSIDE its card (same sticky model as Publicaciones ML's TableShell),
 * the header stays pinned at the top of that scroller, the Producto column
 * stays pinned to the left, and money never wraps. Pass `scrollerRef` so
 * "Todos" virtualization scrolls with that card, not the page.
 */


// A group announced but not built yet: its columns are painted as such.
const SOON_GROUPS = new Set(COLUMN_GROUPS.filter((group) => group.soon).map((group) => group.id));

// How far each level of the "Agrupado" tree steps in under its parent.
const INDENT_PX = 18;

// Column id -> the backend `sort` value it orders by.
const SORT_BY = {
  producto: 'title',
  units: 'units',
  units_24h: 'units_24h',
  units_3d: 'units_3d',
  units_7d: 'units_7d',
  units_15d: 'units_15d',
  units_30d: 'units_30d',
  markup: 'markup',
  markup_delta: 'markup_delta',
  gross: 'gross',
  total_gauss: 'total_gauss',
  total_tp: 'total_tp',
  ads_cost: 'ads_cost',
  sell_out: 'sell_out',
  total_gauss_sell: 'total_gauss_sell',
  markup_sell: 'markup_sell',
  total_gauss_cupones: 'total_gauss_cupones',
  markup_cupones: 'markup_cupones',
  last_sale: 'last_sale',
  ageing: 'ageing',
  stock: 'stock',
};
// What a link may ask the board to sort by (`readMetricasUrl`).
export const BOARD_SORT_KEYS = new Set(Object.values(SORT_BY));

/** The row's ERP stock: "—" ONLY when unknown; a known 0 reads "0" and a
 * negative stock (oversold in the ERP) its number in the danger tone, so
 * neither can pass for "Sin dato". */
function StockCell({ value }) {
  const known = value !== null && value !== undefined;
  const kind = !known ? 'unknown' : value < 0 ? 'negative' : value === 0 ? 'zero' : 'positive';
  const tone = kind === 'negative' ? styles.tone_negative : kind === 'unknown' ? styles.muted : '';
  return (
    <span className={`${styles.units} ${tone}`} data-stock={kind}>
      {known ? formatUnits(value) : '—'}
    </span>
  );
}

/** "Costos TP": the row's known Total TP, or a dash -- marked "incompleto" when its TP-store lines lack a TP
 * cost, plain when it has no TP-store sale -- and the count of lines without a TP cost. Never 0 for unknown. */
function TotalTpCell({ value, incompletos: raw, tpSolo = false }) {
  const { known, incompletos, kind } = tpCellState(value, raw);
  return (
    <div className={styles.gaussCell} data-testid="total-tp-cell" data-tp={kind}>
      {known ? (
        <span className={`${styles.money} ${styles[`money_${moneyTone(value)}`] || ''}`} data-money>
          {formatSignedMoney(value)}
        </span>
      ) : (
        <span className={styles.muted} title={kind === 'none' ? (tpSolo ? 'Sin ventas' : 'Sin ventas de la tienda TP-Link') : undefined}>
          —
        </span>
      )}
      {kind === 'incomplete' && <span className={styles.tpHint}>incompleto</span>}
      {incompletos > 0 && (
        <span className={styles.tpWarn} title={tpIncompleteTitle(incompletos, tpSolo)}>
          <AlertTriangle size={10} aria-hidden="true" />
          {formatUnits(incompletos)}
        </span>
      )}
    </div>
  );
}

/** The row's known sell out, flagging the sold lines it leaves out (a USD sell out without its rate yet: never
 * summed as 0) and the ones whose rate is still an estimate. */
function SellOutCell({ figures }) {
  if (!figures) return <SellMoneyCell value={null} />;
  const { sell_out: value, sell_out_pendientes: pendientes, sell_out_estimados: estimados } = figures;
  if (value == null) return null;
  return (
    <div className={styles.gaussCell}>
      <span className={styles.money} data-money>
        {formatSignedMoney(value)}
      </span>
      {pendientes > 0 && (
        <span className={styles.tpWarn} title={sellOutPendingTitle(pendientes)}>
          <AlertTriangle size={10} aria-hidden="true" />
          {formatUnits(pendientes)}
        </span>
      )}
      {estimados > 0 && (
        <span className={styles.tpHint} title={sellOutEstimatedTitle(estimados)}>
          ≈ {formatUnits(estimados)}
        </span>
      )}
    </div>
  );
}

// The row has its figures but no sold line with a sell out: its c/ SO cells stay empty, they do not apply (the owner:
// "en las filas que no aplica estaría bueno que directamente esté vacío"). The same rule `SellOutCell` follows.
const sellOutNoAplica = (row) => Boolean(row.sell_in_out) && row.sell_in_out.sell_out == null;

function SellMoneyCell({ value, strong = false }) {
  const tone = strong ? moneyTone(value) : null;
  return (
    <span className={`${styles.money} ${strong ? styles.moneyStrong : ''} ${tone ? styles[`money_${tone}`] || '' : ''}`} data-money>
      {formatSignedMoney(value)}
    </span>
  );
}

function UnitsCell({ value, strong }) {
  return (
    <span className={`${styles.units} ${strong ? styles.strong : ''} ${value ? '' : styles.muted}`}>
      {formatUnits(value)}
    </span>
  );
}

function DeltaBadge({ value, compact }) {
  const tone = deltaTone(value);
  if (!tone) return <span className={styles.muted}>—</span>;
  return (
    <span className={compact ? styles.deltaText : styles.delta} data-tone={tone}>
      {formatDeltaPp(value)}
    </span>
  );
}

function ProductBadges({ row, canSeeMargin }) {
  const badges = [];
  if (canSeeMargin && row.markup_pct !== null && row.markup_pct < 0) badges.push('PÉRDIDA');
  if (row.alerts.includes('sin_ventas_30d') && row.alerts.includes('ageing_60d')) badges.push('INMOVILIZADO');
  const adsKind = adsRowKind(row);
  return (
    <>
      {badges.map((badge) => (
        <span key={badge} className={styles.dangerBadge}>
          {badge}
        </span>
      ))}
      {adsKind && <span className={styles.adsBadge}>{ADS_ROW_BADGES[adsKind]}</span>}
    </>
  );
}

/** "12 productos · 31 publicaciones": what a group row sums. */
function groupCounts(row) {
  const products = row.products_count ?? 0;
  const pubs = row.publications_count ?? 0;
  return `${products === 1 ? '1 producto' : `${products} productos`} · ${pubs === 1 ? '1 publicación' : `${pubs} publicaciones`}`;
}

/** How far a row sits under its parent: the CSS indents by `--indent`. */
function indentStyle(depth) {
  return { '--indent': `${depth * INDENT_PX}px` };
}

/** A node of the "Agrupado" tree: what it opens into (`child_level`), its level's tag
 * and, at the top, the stack icon; deeper nodes drop the icon to leave the room to
 * the indentation. */
function GroupCell({ row, depth, expanded, onToggle }) {
  const opensInto = LEVEL_NOUNS[row.child_level]?.all ?? 'los productos';
  return (
    <div className={styles.product} style={indentStyle(depth)} data-node-level={row.level}>
      <button
        type="button"
        className={styles.expand}
        aria-expanded={expanded}
        aria-label={`${expanded ? 'Ocultar' : 'Ver'} ${opensInto} de ${row.title}`}
        onClick={onToggle}
      >
        {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
      </button>
      {depth === 0 && (
        <span className={styles.thumb} aria-hidden="true">
          <Layers size={18} />
        </span>
      )}
      <div className={styles.productText}>
        <div className={styles.titleLine}>
          {row.level && <span className={styles.levelTag}>{LEVEL_LABELS[row.level] ?? row.level}</span>}
          <span className={styles.title} title={row.title}>
            {row.title}
          </span>
        </div>
        <div className={styles.meta} title={groupCounts(row)}>
          <span>{groupCounts(row)}</span>
        </div>
      </div>
    </div>
  );
}

function Thumb({ row }) {
  if (row.thumbnail) return <img className={styles.thumb} src={row.thumbnail} alt="" loading="lazy" />;
  return (
    <span className={styles.thumb} aria-hidden="true">
      <Package size={18} />
    </span>
  );
}

function ProductCell({ row, groupBy, canSeeMargin, isSub, depth, expanded, onToggle }) {
  if (groupBy === 'group' && row.child_level) {
    return <GroupCell row={row} depth={depth} expanded={expanded} onToggle={onToggle} />;
  }
  if (groupBy === 'group') {
    // The last level of the tree is PRODUCTS: sku and brand over the title.
    return (
      <div className={styles.subProduct} style={indentStyle(depth)}>
        <div className={styles.subLine} title={[row.sku, row.marca].filter(Boolean).join(' · ') || undefined}>
          <CornerDownRight size={12} className={styles.subArrow} aria-hidden="true" />
          {row.sku && <span className={styles.sku}>{row.sku}</span>}
          {row.marca && (
            <>
              <span className={styles.dotSep}>·</span>
              <span className={styles.descriptor}>{row.marca}</span>
            </>
          )}
        </div>
        <div className={styles.subTitle} title={row.title}>
          {row.title}
        </div>
      </div>
    );
  }
  if (isSub) {
    return (
      <div className={styles.subProduct}>
        <div
          className={styles.subLine}
          title={[row.mla, row.listing_kind && listingKindLabel(row.listing_kind), row.is_best && 'Mejor', publicationDescriptor(row)]
            .filter(Boolean)
            .join(' · ')}
        >
          <CornerDownRight size={12} className={styles.subArrow} aria-hidden="true" />
          <span className={styles.mla}>{row.mla}</span>
          <ListingKindBadge kind={row.listing_kind} />
          {row.is_best && <span className={styles.bestBadge}>Mejor</span>}
          <span className={styles.dotSep}>·</span>
          <span className={styles.descriptor}>{publicationDescriptor(row)}</span>
        </div>
        <div className={styles.subTitle} title={row.title}>
          {row.title}
        </div>
      </div>
    );
  }
  const isProduct = groupBy === 'product';
  const pubsText = row.publications_count === 1 ? '1 publicación' : `${row.publications_count} publicaciones`;
  return (
    <div className={styles.product}>
      {isProduct && (
        <button
          type="button"
          className={styles.expand}
          aria-expanded={expanded}
          aria-label={`${expanded ? 'Ocultar' : 'Ver'} publicaciones de ${row.title}`}
          onClick={onToggle}
        >
          {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        </button>
      )}
      <Thumb row={row} />
      <div className={styles.productText}>
        <div className={styles.titleLine}>
          <span className={styles.title} title={row.title}>
            {isProduct ? row.title : row.mla}
          </span>
          {!isProduct && <ListingKindBadge kind={row.listing_kind} />}
          <ProductBadges row={row} canSeeMargin={canSeeMargin} />
        </div>
        <div
          className={styles.meta}
          title={
            isProduct
              ? [row.sku, row.marca, pubsText].filter(Boolean).join(' · ')
              : [publicationDescriptor(row), row.title].filter(Boolean).join(' · ')
          }
        >
          {isProduct && isSinProducto(row) ? (
            // A fuera line whose code is no catalog product: no brand, no publication; its code when it has one.
            <>
              <span className={styles.sku}>{row.sku || '—'}</span>
              <span className={styles.dotSep}>·</span>
              <span className={styles.sinProductoTag}>Sin producto</span>
            </>
          ) : isProduct ? (
            <>
              {row.sku && <span className={styles.sku}>{row.sku}</span>}
              {row.marca && (
                <>
                  <span className={styles.dotSep}>·</span>
                  <span>{row.marca}</span>
                </>
              )}
              <span className={styles.dotSep}>·</span>
              <span className={row.publications_count > 1 ? styles.pubsPill : ''}>{pubsText}</span>
            </>
          ) : (
            <>
              <span className={styles.descriptor}>{publicationDescriptor(row)}</span>
              <span className={styles.dotSep}>·</span>
              <span className={styles.metaTitle} title={row.title}>
                {row.title}
              </span>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

// A costo SI in its own currency, as Publicaciones ML and the ficha write it.
const costoSiAmount = (monto, moneda) => (moneda === 'ARS' ? `$ ${formatAmount(monto)}` : `${moneda} ${formatAmount(monto)}`);

const GROUP_BY_ID = new Map(COLUMN_GROUPS.map((group) => [group.id, group]));

/**
 * The header groups over `columns`, in the order the columns come (the user may move them, L75): each run of columns
 * of one group is one header over them. The product group's header names the product column: Canal moved away from
 * it gets an empty one, never a second "Producto".
 */
function headerGroups(columns) {
  const runs = [];
  for (const col of columns) {
    const last = runs.at(-1);
    if (last && last.id === col.group) last.columns.push(col);
    else runs.push({ ...GROUP_BY_ID.get(col.group), id: col.group, columns: [col] });
  }
  return runs.map((run, index) => ({
    ...run,
    key: `${run.id}-${index}`,
    product: run.columns[0].id === 'producto',
    label: run.id === 'producto' && run.columns[0].id !== 'producto' ? '' : run.label,
  }));
}

/** A leaf header's tooltip: its whole text (a narrowed column cuts it), then its explanation when it has one. */
function headerTitle(col) {
  const header = typeof col.header === 'string' ? col.header : '';
  return [header, col.title].filter(Boolean).join(' — ') || undefined;
}

function renderCell(colId, row, ctx) {
  const { isSub } = ctx;
  switch (colId) {
    case 'producto':
      return <ProductCell row={row} {...ctx} />;
    case 'units_24h':
    case 'units_3d':
    case 'units_7d':
    case 'units_15d':
      return <UnitsCell value={row[colId]} />;
    case 'units':
    case 'units_30d':
      return <UnitsCell value={row[colId]} strong />;
    case 'units_trend': {
      const weeks = weeklySums(row.series_units_90d);
      const tone = weeks.length > 1 ? deltaTone(weeks.at(-1) - weeks.at(-2)) : null;
      return (
        <Sparkline
          values={weeks}
          width={isSub ? 80 : 96}
          height={isSub ? 22 : 28}
          tone={tone}
          className={styles.sparkline}
          label="Unidades por semana, 90 días"
        />
      );
    }
    case 'canal':
      return row.canal ? (
        <span className={styles.canalTag} data-canal={row.canal}>
          {ROW_CANAL_LABELS[row.canal] ?? row.canal}
        </span>
      ) : null;
    case 'markup': {
      // A sin producto row has no cost: no markup nor Total Gauss, whatever the figure.
      if (isSinProducto(row)) return <span className={`${styles.markup} ${styles.muted}`}>—</span>;
      const tone = markupTone(row.markup_pct);
      return <span className={`${styles.markup} ${tone ? styles[`tone_${tone}`] : styles.muted}`}>{formatPct(row.markup_pct)}</span>;
    }
    case 'markup_delta':
      return <DeltaBadge value={row.markup_delta_pp} compact={isSub} />;
    case 'markup_trend':
      return (
        <Sparkline
          values={row.series_markup_90d || []}
          width={isSub ? 100 : 120}
          height={isSub ? 24 : 32}
          tone={deltaTone(row.markup_delta_pp)}
          className={styles.sparkline}
          label="Markup diario, 90 días"
        />
      );
    case 'markup_range':
      return (
        <span className={styles.range}>
          {row.markup_min_90d === null ? '—' : `${formatPct(row.markup_min_90d)} / ${formatPct(row.markup_max_90d)}`}
        </span>
      );
    case 'gross':
      return (
        <span className={styles.money} data-money>
          {formatSignedMoney(row.gross)}
        </span>
      );
    case 'total_gauss': {
      if (isSinProducto(row)) return <span className={`${styles.money} ${styles.muted}`}>—</span>;
      const tone = moneyTone(row.total_gauss);
      const mTone = markupTone(row.markup_pct);
      return (
        <div className={styles.gaussCell}>
          <span className={`${styles.money} ${styles.moneyStrong} ${styles[`money_${tone}`] || ''}`} data-money>
            {formatSignedMoney(row.total_gauss)}
          </span>
          {!isSub && row.markup_pct !== null && (
            <span className={`${styles.markupChip} ${mTone ? styles[`chip_${mTone}`] : ''}`}>
              {row.markup_pct > 0 ? '+' : ''}
              {formatPct(row.markup_pct)} markup
            </span>
          )}
        </div>
      );
    }
    case 'costo_canal':
      // A sin producto row has no cost (C5 sends null; never trust a figure for it).
      return (
        <span className={`${styles.money} ${isSinProducto(row) || row.costo == null ? styles.muted : ''}`} data-money>
          {isSinProducto(row) ? '—' : formatSignedMoney(row.costo)}
        </span>
      );
    case 'costo_tp':
      // `tplink.solo`: the row's TP cost; absent when none of its operations has one (a dash, never 0).
      return (
        <span className={`${styles.money} ${row.costo_tp == null ? styles.muted : ''}`} data-money>
          {row.costo_tp == null ? '—' : formatSignedMoney(row.costo_tp)}
        </span>
      );
    case 'total_tp':
      return <TotalTpCell value={row.total_tp} incompletos={row.tp_incompletos} tpSolo={ctx.tpSolo} />;
    case 'ads_cost':
      return (
        <span className={styles.money} data-money>
          {formatSignedMoney(row.ads?.cost)}
        </span>
      );
    case 'last_sale': {
      const { when, ago } = formatLastSale(row.last_sale_at, ctx.now);
      return (
        <div className={styles.lastSale}>
          <span className={styles.when}>{when}</span>
          {!isSub && <span className={styles.ago}>{ago}</span>}
        </div>
      );
    }
    case 'ageing': {
      const tone = ageingTone(row.ageing_days);
      return (
        <span className={`${styles.ageing} ${tone ? styles[`chip_${tone}`] : ''}`}>{formatAgeing(row.ageing_days)}</span>
      );
    }
    case 'stock':
      // `productos_erp.stock` of the row's product; "—" when the ERP has none.
      return <StockCell value={row.stock} />;
    // The Auditoría de stock's own figures of the row's product (metricas-rotacion L1); "—" for a group row, "sin
    // producto", or a product without figures (not read yet, a kit, a failed read).
    case 'cobertura':
    case 'rotacion': {
      const id = productoDeFila(row);
      const ventas = id == null ? null : ctx.rotacion?.get(id);
      if (!ventas) return <span className={styles.placeholder}>—</span>;
      return colId === 'cobertura' ? (
        <CoverageCell ventas={ventas} ventana={VENTANA_ROTACION_CELDA} />
      ) : (
        <RotationCell ventas={ventas} ventana={VENTANA_ROTACION_CELDA} />
      );
    }
    // Sell out (Costo SI T3 D1: the cost is costo SI, the sell out is added to the profit): null (dashes) when
    // the backend sends none, never a made-up zero. A figure that does not apply to the row (no sold line with a
    // sell out) is left empty so it does not add noise.
    case 'costo':
      return <SellMoneyCell value={row.sell_in_out?.costo} />;
    case 'costo_si':
      // The product's current unit costo SI, informative (L75), in its own currency: a row with no product (a group,
      // "sin producto") has none; a product without a cost says so, never 0.
      if ((row.level && row.level !== 'product') || isSinProducto(row)) return <span className={styles.placeholder}>—</span>;
      if (!row.costo_si) return <span className={styles.muted}>sin costo</span>;
      return <CostoSiCell costoSi={row.costo_si} format={costoSiAmount} />;
    case 'tp_cost_unit':
      return <TpCostUnitCell figures={row.tp_cost} />;
    case 'tp_cost_period':
      return <TpCostPeriodCell row={row} />;
    case 'sell_out':
      return <SellOutCell figures={row.sell_in_out} />;
    case 'total_gauss_sell':
      if (sellOutNoAplica(row)) return null;
      return <SellMoneyCell value={row.sell_in_out?.total_gauss} strong />;
    case 'markup_sell': {
      // Empty when no sell out applies; a dash when it applies but leaves no figure (an unknown cost, interfaz §7,
      // or "Costos TP").
      if (sellOutNoAplica(row)) return null;
      const value = row.sell_in_out?.markup_pct ?? null;
      const tone = markupTone(value);
      return <span className={`${styles.markup} ${tone ? styles[`tone_${tone}`] : styles.muted}`}>{formatPct(value)}</span>;
    }
    // ml-coupon-campaigns S5b: Total Gauss plus sell out and the coupon campaigns' aportes, and the markup with them. Dashes when
    // the backend sends none (no profit view), never a made-up zero.
    case 'total_gauss_cupones':
      return <SellMoneyCell value={row.cupones?.total_gauss} strong />;
    case 'markup_cupones': {
      const value = row.cupones?.markup_pct ?? null;
      const tone = markupTone(value);
      return <span className={`${styles.markup} ${tone ? styles[`tone_${tone}`] : styles.muted}`}>{formatPct(value)}</span>;
    }
    default:
      return <span className={styles.placeholder}>—</span>;
  }
}

const NUMERIC = new Set([
  'units',
  'units_24h',
  'units_3d',
  'units_7d',
  'units_15d',
  'units_30d',
  'markup',
  'gross',
  'total_gauss',
  'costo_canal',
  'costo_tp',
  'total_tp',
  'ads_cost',
  'costo',
  'costo_si',
  'tp_cost_unit',
  'tp_cost_period',
  'sell_out',
  'total_gauss_sell',
  'markup_sell',
  'total_gauss_cupones',
  'markup_cupones',
  // Figures read right-aligned like the numbers beside them; only the sparklines sit centred.
  'markup_delta',
  'markup_range',
  'ageing',
  'stock',
  'cobertura',
  'rotacion',
]);
const CENTERED = new Set(['units_trend', 'markup_trend']);

function cellClass(colId, groupStart, groupEnd) {
  return [
    colId === 'producto' ? styles.colProducto : '',
    NUMERIC.has(colId) ? styles.numeric : '',
    CENTERED.has(colId) ? styles.centered : '',
    groupStart ? styles.groupStart : '',
    groupEnd ? styles.groupEnd : '',
  ]
    .filter(Boolean)
    .join(' ');
}

export default function BoardTable({
  rows,
  columns,
  groupBy,
  canSeeMargin,
  expanded,
  subRows,
  onToggleExpand,
  sort,
  sortDesc,
  onSort,
  now,
  dense = false,
  virtualizeFrom,
  onEndReached,
  scrollerRef,
  columnWidths = {},
  onColumnResize,
  markedKey,
  rotacion,
  tpSolo = false,
}) {
  // "Todos" (filas-sin-limite S3): past `virtualizeFrom` rows only the rows in view are in the DOM, each board row
  // with what it opened into in its own measured `<tbody>`. With `scrollerRef` (the page's `.tableScroll`) the
  // card owns the scroll, like TableShell; without it the page itself scrolls (unit tests).
  const tableRef = useRef(null);
  const { virtual, items, before, after, measureElement } = useVirtualRows({
    rows,
    getRowKey: rowKey,
    virtualizeFrom,
    onEndReached,
    scrollerRef,
    listRef: tableRef,
    markedKey,
  });
  const groups = headerGroups(columns);
  const edges = new Map();
  for (const group of groups) {
    edges.set(group.columns[0].id, { ...(edges.get(group.columns[0].id) || {}), start: true, soon: group.soon });
    const lastId = group.columns.at(-1).id;
    edges.set(lastId, { ...(edges.get(lastId) || {}), end: true, soon: group.soon });
  }
  const ctxBase = { groupBy, canSeeMargin, now, rotacion, tpSolo };
  // A width the user gave a column (L60, px) holds every cell of it, over the CSS widths; without one the column
  // keeps its own. `columns[].resizable` columns get the header grip (`onColumnResize(id, px | null)`).
  const sizeOf = (colId) => {
    const width = columnWidths[colId];
    // Border-box: the grip measures the whole cell, padding included, so that is what the width says.
    return width == null ? undefined : { boxSizing: 'border-box', width, minWidth: width, maxWidth: width };
  };
  const colClass = (col) => {
    const edge = edges.get(col.id) || {};
    return `${cellClass(col.id, edge.start, edge.end)} ${SOON_GROUPS.has(col.group) ? styles.soonCol : ''}`;
  };

  // `depth` 0 is a board row; deeper rows are what an open row opened into.
  // `id` is the row's node id (the keys down to it): the same key under two
  // parents is two rows, so it -- not the key -- names a row and its state.
  const renderRow = (row, { depth = 0, id = nodeId([row.key]) } = {}) => {
    const isSub = depth > 0;
    return (
      <tr
        key={isSub ? `sub-${id}` : row.key}
        data-depth={depth}
        data-find-match={!isSub && markedKey != null && String(markedKey) === String(row.key) ? '' : undefined}
        className={isSub ? `${styles.subRow} ${expanded.has(id) ? styles.openRow : ''}` : expanded.has(id) ? styles.openRow : ''}
      >
        {columns.map((col) => (
          <td key={col.id} className={colClass(col)} style={sizeOf(col.id)} data-col-id={col.id}>
            {renderCell(col.id, row, {
              ...ctxBase,
              isSub,
              depth,
              expanded: expanded.has(id),
              onToggle: () => onToggleExpand(row, { path: JSON.parse(id) }),
            })}
          </td>
        ))}
      </tr>
    );
  };

  const note = (key, id, text, extra) => (
    <tr key={`${key}-${id}`} className={styles.subRow} data-note={key}>
      <td className={styles.colProducto} style={sizeOf('producto')}>
        <span className={styles.subNote}>{text}</span>
        {extra}
      </td>
      <td colSpan={columns.length - 1} />
    </tr>
  );

  // A row and, when it is open, everything it opened into -- recursively for
  // the nodes of the "Agrupado" tree, each level with its own state and notes.
  const renderTree = (row, path, depth) => {
    const id = nodeId(path);
    const out = [renderRow(row, { depth, id })];
    const opensRows = groupBy === 'group' ? Boolean(row.child_level) : groupBy === 'product';
    if (!opensRows || !expanded.has(id)) return out;
    const state = subRows[id];
    const loaded = state?.rows || [];
    for (const sub of loaded) {
      out.push(...renderTree(sub, [...path, sub.key], depth + 1));
    }
    const isGroup = groupBy === 'group';
    const level = state?.level ?? row.child_level;
    const nouns = LEVEL_NOUNS[level] ?? LEVEL_NOUNS.product;
    const loadMore = (
      <button type="button" className={styles.moreButton} onClick={() => onToggleExpand(row, { more: true, path })}>
        {state?.error ? 'Reintentar' : `Ver más ${nouns.plural}`}
      </button>
    );
    if (!state || state.loading) {
      out.push(note('loading', id, `Cargando ${isGroup ? nouns.plural : 'publicaciones'}…`));
    } else if (state.error) {
      const failure = isGroup ? nouns.all : 'las publicaciones';
      // A page that failed after others loaded: retry just that page.
      out.push(note('error', id, `No se pudieron cargar ${failure}.`, isGroup && loaded.length > 0 ? loadMore : null));
    } else if (isGroup && state.total > loaded.length) {
      out.push(note('more', id, `Mostrando ${loaded.length} de ${state.total} ${nouns.plural}`, loadMore));
    } else if (isGroup && loaded.length === 0) {
      out.push(note('empty', id, `No hay ${nouns.plural} para estos filtros.`));
    }
    return out;
  };

  return (
    // "Filas finas" (`dense`): the CSS thins every row; the cells and figures stay the same.
    <table ref={tableRef} className={styles.table} data-density={dense ? 'dense' : 'normal'} data-virtual={virtual ? '' : undefined}>
      <thead>
        <tr className={styles.groupRow}>
          {groups.map((group) => (
            <th
              key={group.key}
              scope="colgroup"
              colSpan={group.columns.length}
              className={`${group.product ? styles.colProducto : styles.groupHead} ${group.soon ? styles.soonHead : ''}`}
              // Over the product column alone it carries the CSS widths too: a hand width must hold it as well.
              style={group.product && group.columns.length === 1 ? sizeOf('producto') : undefined}
              // Cut with "…" only when its columns are narrower than it: the whole label stays in the tooltip.
              title={group.label || undefined}
            >
              {group.label && (
                <span className={styles.groupLabel}>
                  {group.label}
                  {group.soon && <span className={styles.soonBadge}>Próximamente</span>}
                </span>
              )}
            </th>
          ))}
        </tr>
        <tr className={styles.leafRow}>
          {columns.map((col) => {
            const sortKey = col.sortable === false ? null : SORT_BY[col.id];
            const active = sortKey && sortKey === sort;
            const grip = Boolean(col.resizable && onColumnResize);
            return (
              <th
                key={col.id}
                scope="col"
                className={colClass(col)}
                style={sizeOf(col.id)}
                // A column at its minimum cuts its label with "…": the tooltip says it whole, then what it means.
                title={headerTitle(col)}
                // The grip is inside the header: its own name must not become the column's.
                aria-label={grip && typeof col.header === 'string' ? col.header : undefined}
                aria-sort={active ? (sortDesc ? 'descending' : 'ascending') : undefined}
              >
                {sortKey ? (
                  <button type="button" className={styles.sortButton} onClick={() => onSort(sortKey)}>
                    <span className={styles.headLabel}>{col.header}</span>
                    {active &&
                      (sortDesc ? (
                        <ArrowDown size={11} className={styles.sortArrow} aria-hidden="true" />
                      ) : (
                        <ArrowUp size={11} className={styles.sortArrow} aria-hidden="true" />
                      ))}
                  </button>
                ) : (
                  <span className={styles.headLabel}>{col.header}</span>
                )}
                {grip && <ResizeGrip column={{ ...col, key: col.id }} onResize={onColumnResize} />}
              </th>
            );
          })}
        </tr>
      </thead>
      {virtual ? (
        <>
          <tbody aria-hidden="true">
            <tr>
              <td colSpan={columns.length} className={styles.spacer} style={{ height: before }} />
            </tr>
          </tbody>
          {items.map((item) => (
            <tbody key={item.key} ref={measureElement} data-index={item.index}>
              {renderTree(rows[item.index], [rows[item.index].key], 0)}
            </tbody>
          ))}
          <tbody aria-hidden="true">
            <tr>
              <td colSpan={columns.length} className={styles.spacer} style={{ height: after }} />
            </tr>
          </tbody>
        </>
      ) : (
        <tbody>{rows.flatMap((row) => renderTree(row, [row.key], 0))}</tbody>
      )}
    </table>
  );
}
