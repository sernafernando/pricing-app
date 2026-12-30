import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  Clock,
  Coins,
  Download,
  FileSpreadsheet,
  FilterX,
  Gauge,
  Package,
  Rows4,
  ShieldAlert,
  TrendingDown,
  Upload,
} from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import DateRangeFilter from '../components/DateRangeFilter';
import SearchInput from '../components/SearchInput';
import ProductFiltersPanel from '../components/shared/ProductFiltersPanel';
import FacetChips from '../components/ventasMl/FacetChips';
import ColumnPicker from '../components/ventasMl/ColumnPicker';
import PresetMenu from '../components/publicacionesMl/presets/PresetMenu';
import usePresets from '../components/publicacionesMl/presets/usePresets';
import usePresetEntry from '../components/publicacionesMl/presets/usePresetEntry';
import { layoutView, useLayoutStore } from '../hooks/useColumnLayout';
import Pagination from '../components/ventasMl/Pagination';
import { TableFind, useFindNavigation, useTableFind } from '../components/kit';
import SegmentedControl from '../components/metricasMl/SegmentedControl';
import ToggleChips from '../components/metricasMl/ToggleChips';
import SwitchChip from '../components/metricasMl/SwitchChip';
import PromoAplicadaChips from '../components/publicacionesMl/PromoAplicadaChips';
import { AUDIT_PAGE_SIZE } from '../components/metricasMl/auditoria/useMetricasAuditoria';
import {
  AuditColumnTools,
  AuditProductFilters,
  AuditoriaTable,
  AuditoriaValorStock,
  useAuditColumns,
  useAuditFacets,
  useMetricasAuditoria,
} from '../components/metricasMl/auditoria';
import { AUDIT_KPI_OPTIONS, AUDIT_KPIS_STORAGE_KEY } from '../components/metricasMl/auditoria/auditOptions';
import {
  AUDIT_BOARD_GROUP,
  AUDITORIA_LAYOUT_VISTA,
  auditBoardParams,
  auditFacetParams,
  auditRowParams,
} from '../components/metricasMl/auditoria/auditParams';
import PublicidadRestada from '../components/metricasMl/PublicidadRestada';
import AdsKpiBlock from '../components/metricasMl/AdsKpiBlock';
import AdsUnattributedPanel from '../components/metricasMl/AdsUnattributedPanel';
import AdsModeControl from '../components/metricasMl/AdsModeControl';
import MetricasKpiStrip from '../components/metricasMl/MetricasKpiStrip';
import { metricasKpiOptions } from '../components/metricasMl/metricasKpiOptions';
import VentasPorDiaChart from '../components/metricasMl/VentasPorDiaChart';
import MetricasEnviosPanel from '../components/metricasMl/MetricasEnviosPanel';
import BoardTable, { BOARD_SORT_KEYS } from '../components/metricasMl/BoardTable';
import VendedorFilter from '../components/metricasMl/VendedorFilter';
import VendedoresResumen from '../components/metricasMl/VendedoresResumen';
import ClientesResumen from '../components/metricasMl/ClientesResumen';
import SubirPdfModal from '../components/ventasFueraPdf/SubirPdfModal';
import { appendPage } from '../utils/appendPage';
import { PAGE_SIZE_OPTIONS } from './ventasMlTableHelpers';
import { adsRequestParams } from '../utils/metricasMlAds';
import { TP_SOLO_DIMENSION, tpErrorMessage, tpRequestParams, tpSoloSortKey } from '../utils/metricasMlTp';
import { isTpSolo } from '../components/ventasMl/tpMode';
import { COLUMN_GROUPS, DIMENSION_OPTIONS, MARGIN_COLUMNS, ROTACION_OCULTAS, CUPONES_OCULTAS, buildBoardColumns } from '../components/metricasMl/metricasMlColumns';
import useBoardRotacion from '../components/metricasMl/useBoardRotacion';
import { buildStoreChips } from '../constants/tiendasOficiales';
import { useTiendasOficiales } from '../hooks/useTiendasOficiales';
import { buildMetricasMLParams } from '../utils/metricasMlParams';
import {
  CANAL_OPTIONS,
  COSTO_OPTIONS,
  canalInicial,
  canalesPermitidos,
  formatPdfStamp,
  margenBasePermitido,
  margenPermitido,
  ocultasDelTablero,
} from '../utils/metricasMlCanal';
import { ivaAplica, ivaLabel, ivaSortKey, ivaSubRows, ivaView } from '../utils/metricasMlIva';
import {
  DEFAULT_PRESET,
  METRICAS_PRESET_PARAMS,
  defaultSortFor,
  defaultView,
  normalizeMetricasPresetParams,
  readMetricasUrl,
  sortOnGroupChange,
  writeMetricasUrl,
  RESUMEN_CLIENTES,
  RESUMEN_VENDEDORES,
  AUDIT_FILTER_PARAMS,
  SIN_PRODUCTO,
} from '../utils/metricasMlUrl';
import { nodeId } from '../utils/metricasMlLevels';
import { exportMetricasCsv } from '../utils/ventasMlExport';
import { exportMetricasSheets, isSheetsExportEnabled, loadGoogleIdentity } from '../utils/googleSheetsExport';
import { timeAgo } from '../utils/ventasMlFormat';
import { formatSignedMoney } from '../utils/ventasMlTone';
import {
  AGEING_BUCKET_TONES,
  AGEING_LABELS,
  AGEING_OPTIONS,
  PUB_STATUS_LABELS,
  PUB_STATUS_OPTIONS,
  PUB_TYPE_LABELS,
  PUB_TYPE_OPTIONS,
  STOCK_HINTS,
  STOCK_LABELS,
  STOCK_OPTIONS,
  formatUnits,
} from '../utils/metricasMlFormat';
import SheetsNotice from '../components/sheets/SheetsNotice';
import useWarnBeforeUnload from '../hooks/useWarnBeforeUnload';
import useHiddenKpis from '../hooks/useHiddenKpis';
import useRowDensity from '../hooks/useRowDensity';
import useIsPhone from '../hooks/useIsPhone';
import MetricasPhone from '../components/metricasMl/mobile/MetricasPhone';
import { PhoneFiltersButton } from '../components/kit/PhoneFilters';
import FilterSheet, { SheetFold, SheetSection } from '../components/metricasMl/mobile/FilterSheet';
import { activeFilterChips, phoneSortOptions } from '../components/metricasMl/mobile/phoneBoard';
import RankingMarcas from '../components/metricasMl/RankingMarcas';
import useSettledParams from '../components/metricasMl/useSettledParams';
import usePanelLayout from '../components/metricasPaneles/usePanelLayout';
import PanelStack, { PanelesPicker } from '../components/metricasPaneles/PanelStack';
import MetricasTopBar from '../components/metricasPaneles/MetricasTopBar';
import topBarStyles from '../components/metricasPaneles/MetricasTopBar.module.css';
import styles from './MetricasML.module.css';

/**
 * Métricas ML — the "stock-market board" of how each PRODUCT sells and
 * earns on Mercado Libre, and which PUBLICATION of it performs best
 * (ODD `metricas-ml-tablero` T4, design `docs/design/metricas-ml/tablero.png`).
 *
 * One request per filter change (`GET /ml-metricas/board`) brings the page
 * of rows, the KPI strip (whole filtered set) and every chip count; a
 * product's publications load when it is expanded, under the SAME filters
 * (`buildMetricasMLParams` is the one place params are built). Margin
 * figures exist only when the backend says `can_see_margin`.
 */

const DEFAULT_PAGE_SIZE = 50;
// "Todos" (filas-sin-limite S3): every row of the board, no cap, in one page. Same token as Publicaciones ML's.
// Its rows come BOARD_PART at a time (`BOARD_PART` in `routers/ml_metricas.py`) as the table's end comes into view,
// until the board's total; past VIRTUALIZE_FROM rows the table renders only the rows in view.
const ALL_ROWS = 9999;
const BOARD_PART = 2000;
const VIRTUALIZE_FROM = 100;
// The board's column layout and presets (L60/L61): their view on the server, the permission that writes the shared
// presets, and the narrowest the product column goes by hand.
const METRICAS_VISTA = 'metricas';
const SHARED_PRESETS_PERMISSION = 'ml_metricas.presets_compartidos';
const PRODUCT_MIN_WIDTH = 200;
// The picker's groups are the board's header groups, by name (L75): a group moves as a block.
const GROUP_LABELS = new Map(COLUMN_GROUPS.map((group) => [group.id, group.label]));
// A phone shows the board as cards, 20 at a time: "Cargar 20 más" appends the next 20, the way "Todos" appends its
// parts (handoffs `mobile-metricas-pubml-tarea` T1).
const PHONE_PAGE = 20;
const BOARD_PAGE_SIZES = [...PAGE_SIZE_OPTIONS, ALL_ROWS];
const boardSizeLabel = (size) => (size === ALL_ROWS ? 'Todos' : String(size));
const boardRowKey = (row) => row.key;
// Ageing buckets whose rows, by definition, sold nothing in the last 30 days.
const STALE_AGEING_BUCKETS = new Set(['from_31_to_60', 'over_60']);
// The board's period cap (`MAX_PERIOD_DAYS` in `routers/ml_metricas.py`).
const MAX_PERIOD_DAYS = 366;
const PERIOD_LIMIT_MESSAGE = 'El período máximo es de 1 año';
const PERIOD_LABELS = {
  hoy: 'hoy',
  ayer: 'ayer',
  '3d': '3D',
  '7d': '7D',
  '14d': '14D',
  '30d': '30D',
  mesActual: 'mes',
  '3m': '3M',
};
// Por fuera's views: the board's rows, "Resumen por vendedor" or "Clientes".
const VISTA_OPTIONS = [
  { value: '', label: 'Detalle' },
  { value: RESUMEN_VENDEDORES, label: 'Por vendedor' },
  { value: RESUMEN_CLIENTES, label: 'Clientes' },
];
// The sales panels in the audit have their own ids (owner 23/12): the saved layout is shared by both views, and one
// hidden in Métricas must not arrive hidden there.
const AUDIT_OWN = { ranking_marcas: 'ranking_marcas_auditoria', ventas_dia: 'ventas_dia_auditoria', envios: 'envios_auditoria' };
// The board's panels, in their default order (metricas-auditoria S7): each user moves, folds or removes them.
const PANELES = [
  { id: 'filtros', label: 'Filtros' },
  { id: 'publicidad', label: 'Publicidad restada' },
  { id: 'kpis', label: 'Resumen' },
  { id: AUDIT_OWN.ranking_marcas, label: 'Ranking de marcas', after: 'kpis' },
  { id: AUDIT_OWN.ventas_dia, label: 'Ventas por día', after: AUDIT_OWN.ranking_marcas },
  { id: AUDIT_OWN.envios, label: 'Envíos', after: AUDIT_OWN.ventas_dia },
  { id: 'ranking_marcas', label: 'Ranking de marcas' },
  { id: 'ventas_dia', label: 'Ventas por día' },
  { id: 'envios', label: 'Envíos' },
  { id: 'ads', label: 'Publicidad' },
  { id: 'tabla', label: 'Tablero' },
  { id: 'sin_atribuir', label: 'Publicidad sin atribuir' },
];
// The stock audit is a view of this page, locked (`vistaFija="auditoria"`, mounted at /auditoria-stock): an old link
// to it here goes there, only for users with the audit's permission -- its permission alone, or a link that is the
// audit's own (its old "Ocultar sin stock" or a panel). Without that permission the board ignores those params, as
// /auditoria-stock would only send them home. In the audit view that redirect never fires.
const AUDIT_PERMISSION = 'ml_publicaciones.ver_auditoria_stock';
const AUDIT_TABS = ['auditoria', 'auditoria_valor'];
// What such a link carries over: the filters the audit screen reads, named the same.
const AUDIT_LINK_PARAMS = ['q', 'canal', 'marcas', 'categorias', 'subcategorias', 'pms', 'sin_stock'];
// The audit view's "Promo aplicada" chips (the URL's `promo_aplicada`, as Publicaciones ML names it).
const PROMO_APLICADA_VALUES = ['con', 'sin'];
const PROMO_APLICADA_LABELS = { con: 'Con promo aplicada', sin: 'Sin promo aplicada' };
// The audit view's subtitle: the stock is today's, the sales follow the Período.
const AUDITORIA_DESCRIPCION = 'Stock a costo en USD y ARS por marca, categoría y producto; las ventas siguen el período elegido';
const VISTA_NOMBRES = { [RESUMEN_VENDEDORES]: 'Resumen por vendedor', [RESUMEN_CLIENTES]: 'Clientes' };
const GROUP_OPTIONS = [
  { value: 'product', label: 'Producto' },
  { value: 'publication', label: 'Publicación' },
  { value: 'group', label: 'Agrupado' },
];
// A node of the "Agrupado" tree opens into the level below it this many rows at
// a time ("Ver más" loads the next page of THAT node).
const GROUP_NODES_PAGE = 100;
const GROUP_NODES_URL = '/ml-metricas/board/group-nodes';
const COMPARE_OPTIONS = [
  { value: 'periodo_anterior', label: 'Período anterior' },
  { value: 'anio_anterior', label: 'Mismo período año pasado' },
];
const ALERTS = [
  { value: 'sin_ventas_30d', label: 'Sin ventas 30d', icon: AlertTriangle, tone: 'warning', canales: ['ml', 'todo'] },
  { value: 'ageing_60d', label: 'Ageing > 60d', icon: Clock, tone: 'danger', canales: ['ml', 'todo'] },
  { value: 'margen_cayendo', label: 'Markup cayendo', icon: TrendingDown, tone: 'danger', margin: true },
  // Fuera lines whose code is no catalog product (vpf-metricas-canal-fe C3): first on Por fuera, last on Todo.
  { value: 'sin_producto', label: 'Sin producto', icon: Package, tone: 'neutral', canales: ['fuera', 'todo'] },
  // The lines without a TP cost (sin-costo-filtro, owner 21/12): only while the board reads the TP costs. Its label
  // never says "TP", for the TP-Link role too; the KPI's "N sin costo" count turns it on as well.
  { value: 'sin_costo', label: 'Sin costo', icon: Coins, tone: 'warning', tp: true },
];
const SIN_COSTO = 'sin_costo';
// Por fuera's alerts in the approved mockup's order.
const FUERA_ALERT_ORDER = ['sin_producto', 'margen_cayendo'];
const alertsOf = (canal) => {
  const shown = ALERTS.filter((alert) => !alert.canales || alert.canales.includes(canal));
  if (canal !== 'fuera') return shown;
  return FUERA_ALERT_ORDER.map((value) => shown.find((alert) => alert.value === value)).filter(Boolean);
};
// What the cost selector's line says on each channel (approved mockups 1 and 2).
const COSTO_HINTS = {
  todo: 'Costo D = Precio Costo × (1 + Costo D %), el % vigente a la fecha de cada venta (Admin → Constantes Pricing). ML usa su costo de siempre.',
  fuera: 'Costo D = Precio Costo × (1 + Costo D %), el % vigente a la fecha de cada venta (Admin → Constantes Pricing). El markup sale de acá, no del PDF.',
};

/** What the audit's rows are, by its "Ver por". */
const AUDIT_NOUNS = { marca: 'marcas', categoria: 'categorías', producto: 'productos' };
const ROWS_WITHOUT_OPERATIONS_HINT = 'Sin operaciones en el período, pero hay filas de esta tienda con los filtros actuales';

/** The preset params of the audit in a URL: its filters. */
const auditUrlFilters = (params) =>
  Object.fromEntries([...params].filter(([key, value]) => AUDIT_FILTER_PARAMS.includes(key) && value !== ''));

/** The audit view's "Promo aplicada" of a URL (`con` | `sin`, else none). */
const promoAplicadaOf = (params) => (PROMO_APLICADA_VALUES.includes(params.get('promo_aplicada')) ? params.get('promo_aplicada') : '');

/** The tooltip of each store chip that counts 0 operations but still selects rows (`stores_with_rows`). */
function storeChipHints({ options, counts }, facets) {
  const withRows = new Set(facets?.stores_with_rows ?? []);
  const hints = {};
  for (const value of options) {
    if (!counts?.[value] && value.split(',').some((id) => withRows.has(id))) hints[value] = ROWS_WITHOUT_OPERATIONS_HINT;
  }
  return hints;
}

/** `next` after `previous`, without any row `previous` already has: a metric
 * that moved between two pages shifts the order, and a repeated row would
 * duplicate its React key. */
function appendNew(previous, next) {
  const seen = new Set(previous.map((row) => row.key));
  return [...previous, ...next.filter((row) => !seen.has(row.key))];
}

// Total TP exists only with "Costos TP" on (the backend answers 422 otherwise): turning it off leaves that sort
// for the grouping's default one.
function withoutTpSort(sort, groupBy) {
  return sort.key === 'total_tp' ? defaultSortFor(groupBy) : sort;
}

// Sorts that need a view mode a link does not carry (Costos TP, Publicidad): the board answers 422 without it.
const MODE_SORTS = new Set(['total_tp', 'ads_cost']);

/** What a link may sort by: never a sort that needs a view mode, nor a margin one without the profit view. */
function linkSortKeys(canSeeMargin) {
  return new Set([...BOARD_SORT_KEYS].filter((key) => !MODE_SORTS.has(key) && (canSeeMargin || !MARGIN_COLUMNS.has(key))));
}

// The page's subtitle per channel: it names the view, the heading is always "Métricas".
const VISTA_DESCRIPCION = {
  ml: 'Mercado Libre: rendimiento y rentabilidad por producto y publicación',
  fuera: 'Por fuera: rendimiento y rentabilidad de las ventas por fuera, por producto',
  todo: 'Todo: Mercado Libre y ventas por fuera, por producto',
};

/**
 * `vistaFija="auditoria"` is the Auditoría de stock (owner 21/12: "era usar métricas hacer una vista que cambie la
 * tabla a la de auditoría"; 23/12: "le falta todos los kpi de métricas"): this same page -- period, search, filters,
 * channel, KPIs, panels, URL -- with the table swapped for the audit's. The KPIs and panels are Métricas' own, from the
 * same board request (asked for one row, apart from the audit's), and the audit's stock cards follow them. Every filter
 * on screen drives the KPIs, the panels and the table alike (`auditRowParams` reads the board's own params).
 */
export default function MetricasML({ vistaFija = null }) {
  const esAuditoria = vistaFija === 'auditoria';
  const { permisos, tienePermiso } = usePermisos();
  // A `tplink.solo` user (backend P5b): the TP store group with TP costs always on, no Gauss figure, no PM, and
  // "Agrupado" by tienda only. The backend enforces it; the screen offers nothing it would refuse.
  const tpSolo = isTpSolo(permisos);
  // The channels this viewer may use (vpf-metricas-canal-fe S5 / C4): ML with `ml_metricas.ver` or the old dashboard's
  // `ventas_ml.ver_dashboard`, Por fuera with `ventas_fuera.ver_metricas_pdf`, Todo with both. The page opens with any.
  const canales = canalesPermitidos(tienePermiso, { tpSolo });
  const canalesKey = canales.join(',');
  // The audit view opens with its own permission alone (a viewer without Métricas' channels reads it on ML).
  const puedeVer = esAuditoria ? tienePermiso(AUDIT_PERMISSION) : canales.length > 0;
  // Métricas' KPIs need Métricas' own permissions, in the audit view too.
  const verKpis = canales.length > 0;
  // The PDF upload (T3 wires the modal to this state): only with `ventas_fuera.subir_pdf`.
  const puedeSubirPdf = tienePermiso('ventas_fuera.subir_pdf');
  const [subirPdfAbierto, setSubirPdfAbierto] = useState(false);
  const dimensionOptions = tpSolo ? DIMENSION_OPTIONS.filter((option) => option.value === TP_SOLO_DIMENSION) : DIMENSION_OPTIONS;
  // The whole profit view (ads toggle, Costos TP, margin sorts): same permission as the backend's (it answers 403
  // otherwise). A `tplink.solo` user has the profit view without it (backend `_viewer`), so it gets the toggle too.
  // The old dashboard's pair sees only the base margin (`margenBasePermitido`), never these.
  const puedeVerGanancia = tpSolo || tienePermiso('ml_metricas.ver_ganancia');
  const latestRequestRef = useRef(0);
  // The board request in flight: a newer one, or leaving the page, aborts it, and the server stops its queries.
  const boardAborterRef = useRef(null);
  // Bounded table scroller (sticky headers + "Todos" virtualization), same role as TableShell's scroller.
  const tableScrollerRef = useRef(null);
  const [searchParams, setSearchParams] = useSearchParams();
  // For a user with the audit's permission, an old link to the stock audit (any `sin_stock` or an audit `tab`), or
  // no Métricas permission, goes to its own screen, with the search, channel and product filters that screen reads
  // too; the board is never asked for it.
  const auditoriaLink = useMemo(() => {
    if (esAuditoria || !tienePermiso(AUDIT_PERMISSION)) return null;
    const auditLink = searchParams.has('sin_stock') || AUDIT_TABS.includes(searchParams.get('tab'));
    if (!auditLink && puedeVer) return null;
    const next = new URLSearchParams();
    for (const key of AUDIT_LINK_PARAMS) if (searchParams.get(key)) next.set(key, searchParams.get(key));
    const query = next.toString();
    return query ? `/auditoria-stock?${query}` : '/auditoria-stock';
  }, [esAuditoria, tienePermiso, puedeVer, searchParams]);
  useEffect(() => {
    if (esAuditoria) document.title = 'Auditoría de stock';
  }, [esAuditoria]);
  const navigate = useNavigate();
  useEffect(() => {
    if (auditoriaLink) navigate(auditoriaLink, { replace: true });
  }, [auditoriaLink, navigate]);
  // The view a link describes (period, grouping, filters, sort; `defaultView` where it says nothing): the URL then
  // follows the state, so a reload keeps the view and a filtered view can be shared (U1).
  const [fromUrl] = useState(() => readMetricasUrl(searchParams, { sortKeys: linkSortKeys(puedeVerGanancia), canales, auditoria: esAuditoria }));
  // The query this page wrote last: a different one is a link followed while the page is open.
  const writtenQueryRef = useRef(searchParams.toString());

  // The board's column layout (shown columns and widths) and its presets, per user on the server like Publicaciones
  // ML's (L60/L61): one view, `metricas`. A preset also keeps the board's params of the URL.
  const vistaLayout = esAuditoria ? AUDITORIA_LAYOUT_VISTA : METRICAS_VISTA;
  const layoutStore = useLayoutStore(vistaLayout);
  // "Con IVA" is Métricas' choice, kept with its layout: the audit's Por fuera KPIs read it there, so both screens say
  // the same Facturado.
  const metricasStore = useLayoutStore(esAuditoria && canales.includes('fuera') ? METRICAS_VISTA : null);
  const ivaStore = esAuditoria ? metricasStore : layoutStore;
  const presets = usePresets(vistaLayout);
  const presetParams = useMemo(
    () => (esAuditoria ? auditUrlFilters(searchParams) : normalizeMetricasPresetParams(searchParams)),
    [esAuditoria, searchParams],
  );
  // A preset's params replace the board's params of the URL at once; the sync below then sets the view from them.
  const applyPresetParams = useCallback(
    (params, options) =>
      setSearchParams((prev) => {
        const next = new URLSearchParams();
        const own = esAuditoria ? AUDIT_FILTER_PARAMS : METRICAS_PRESET_PARAMS;
        for (const [key, value] of prev) if (!own.includes(key)) next.append(key, value);
        for (const [key, value] of Object.entries(esAuditoria ? params : normalizeMetricasPresetParams(params))) next.set(key, value);
        return next;
      }, options),
    [esAuditoria, setSearchParams],
  );
  // The audit's preset also keeps its table's level and sort (`useAuditColumns`, below): the entry applies it whole.
  const applyAuditPresetRef = useRef(null);
  const applyEntryParams = useCallback(
    (params, options) => (esAuditoria ? applyAuditPresetRef.current(params, options) : applyPresetParams(params, options)),
    [esAuditoria, applyPresetParams],
  );
  // The remembered preset, against a link with the board's params (the link wins): the board waits for it.
  const presetEntry = usePresetEntry({
    vista: vistaLayout,
    store: layoutStore,
    presets,
    hasListParams: Object.keys(presetParams).length > 0 || (esAuditoria && searchParams.has('sin_stock')),
    applyPresetParams: applyEntryParams,
  });

  const [range, setRange] = useState(fromUrl.range);
  const [compararCon, setCompararCon] = useState(fromUrl.compararCon);
  const [groupBy, setGroupBy] = useState(fromUrl.groupBy);
  // What the "Agrupado" view sums by (ignored by the other views).
  const [dimension, setDimension] = useState(fromUrl.dimension);
  const [searchQuery, setSearchQuery] = useState(fromUrl.searchQuery);
  const [productFilters, setProductFilters] = useState(fromUrl.productFilters);
  const [storeFilter, setStoreFilter] = useState(fromUrl.storeFilter);
  // A TP-only user has no store nor brand filter on screen: a store or brand that came in a link would narrow the
  // board with no visible control, so it is dropped (the backend keeps the TP scope).
  useEffect(() => {
    if (!tpSolo) return;
    if (storeFilter) setStoreFilter('');
    if (productFilters.marcas.length) setProductFilters((actual) => ({ ...actual, marcas: [] }));
  }, [tpSolo, storeFilter, productFilters.marcas]);
  const { tiendas, getLabel } = useTiendasOficiales();
  const [pubStatus, setPubStatus] = useState(fromUrl.pubStatus);
  const [pubType, setPubType] = useState(fromUrl.pubType);
  const [pubStatusExclude, setPubStatusExclude] = useState(fromUrl.pubStatusExclude);
  const [pubTypeExclude, setPubTypeExclude] = useState(fromUrl.pubTypeExclude);
  const [alerts, setAlerts] = useState(fromUrl.alerts);
  // The audit view's own filter, in the URL as Publicaciones ML names it (`promo_aplicada`).
  const [promoAplicada, setPromoAplicada] = useState(() => (esAuditoria ? promoAplicadaOf(searchParams) : ''));
  const [stock, setStock] = useState(fromUrl.stock);
  const [stockExclude, setStockExclude] = useState(fromUrl.stockExclude);
  const [ageing, setAgeing] = useState(fromUrl.ageing);
  const [ageingExclude, setAgeingExclude] = useState(fromUrl.ageingExclude);
  // "Solo con ventas en el período": on by default -- a short period shows
  // what sold in it, not the whole catalog (ODD "Período y stock" PS1). Off in the audit: it must show the stock nobody sold.
  const [soloConVentas, setSoloConVentas] = useState(fromUrl.soloConVentas);
  // The ads toggle's position (`off | mla | todo`); a view mode, so "Limpiar filtros" leaves it alone.
  const [publicidad, setPublicidad] = useState('off');
  // "Costos TP" (TP cost on the TP store's operations, Total TP next to Total Gauss): off by default, a view mode
  // like the ads toggle. `tpError` says why the board turned it back off (403 / 503) until it is turned on again.
  // A link filtered by "Sin costo" opens with the TP costs on: that filter only exists with them (sin-costo-filtro).
  const [costosTp, setCostosTp] = useState(() => fromUrl.alerts.includes(SIN_COSTO));
  const [tpError, setTpError] = useState(null);
  const [sort, setSort] = useState(fromUrl.sort);
  // The channel and what only the fuera lines have: the cost they use and their empresa / vendedor filters.
  const [canalElegido, setCanal] = useState(fromUrl.canal);
  const [costo, setCosto] = useState(fromUrl.costo);
  const [empresas, setEmpresas] = useState(fromUrl.empresas);
  const [vendedores, setVendedores] = useState(fromUrl.vendedores);
  // Por fuera's "Resumen por vendedor" (vpf-vendedores-multi L1): one row per salesperson instead of the board's rows.
  const [resumen, setResumen] = useState(fromUrl.resumen);
  // The channel shown: the chosen one while the viewer may use it (permissions can arrive after the first render).
  // With none of Métricas' channels (an audit-only viewer) it is ML, as the audit always had.
  const canal = canalInicial(canalElegido, canales);
  const esFuera = canal === 'fuera';
  const esMl = canal === 'ml';
  // The Por fuera figures the user lacks (fuera and todo) and the coupons on Por fuera: their columns, KPIs, sorts and
  // Publicidad stay out.
  const ocultas = useMemo(() => ocultasDelTablero(canal, tienePermiso), [canal, tienePermiso]);
  const verRotacion = tienePermiso('ml_metricas.ver');
  // "Restar publicidad" moves Total Gauss: in todo it needs the por fuera ganancia too (the API answers 403).
  const adsPermitido = puedeVerGanancia && !esFuera && !ocultas.has('total_gauss');
  const [offset, setOffset] = useState(0);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);

  const [board, setBoard] = useState(null);
  // "Todos" in parts (and a phone's pages of 20): the request they belong to, its params, the next offset, the step
  // and the board's total.
  const partsRef = useRef(null);
  // A part of "Todos" that failed: said under the table with its own "Reintentar", never a list cut short in silence.
  const [moreError, setMoreError] = useState(false);
  // A phone's "Cargar 20 más" while its part is on the way.
  const [loadingMore, setLoadingMore] = useState(false);
  const isPhone = useIsPhone();
  const allRows = !isPhone && pageSize === ALL_ROWS;
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [errorKind, setErrorKind] = useState(null);
  // A 422 (a period or filter the board refuses) is the operator's to fix:
  // its message is shown as is, never the generic "error al cargar".
  const [rejectedMessage, setRejectedMessage] = useState(null);
  // The backend's reason for a 403 (e.g. a seller with no GBP seller linked, metricas-vendedor-scope S2).
  const [forbiddenMessage, setForbiddenMessage] = useState(null);
  const [expanded, setExpanded] = useState(() => new Set());
  // What each open row opened into, by node id (the path of keys down to it, so
  // the same key under two parents is two nodes): a product's publications or
  // a node's next level (`{ loading, rows, total, level, fetched, error }`).
  const [subRows, setSubRows] = useState({});
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState(null);
  const [exportingSheets, setExportingSheets] = useState(false);
  // The sheet is written from this page: a reload or a closed tab would cut it halfway.
  useWarnBeforeUnload(exportingSheets);
  // What "Exportar a Sheets" left to say that is not an error: a cancelled popup, or the link to the new sheet (shown even when its tab opened: a browser can block it silently).
  const [sheetsNotice, setSheetsNotice] = useState(null);
  const sheetsEnabled = isSheetsExportEnabled();
  useEffect(() => {
    if (sheetsEnabled) loadGoogleIdentity().catch(() => {}); // ready before the click; a failure shows on the click
  }, [sheetsEnabled]);

  const filterParams = useMemo(
    () => ({
      ...(esAuditoria &&
        auditBoardParams({ canal, storeFilter, pubStatus, pubType, pubStatusExclude, pubTypeExclude, promoAplicada, stock, stockExclude })),
      ...buildMetricasMLParams({
        fechaDesde: range.desde,
        fechaHasta: range.hasta,
        compararCon,
        groupBy: esAuditoria ? AUDIT_BOARD_GROUP : groupBy,
        dimension,
        searchQuery,
        productFilters,
        storeFilter,
        pubStatus,
        pubType,
        pubStatusExclude,
        pubTypeExclude,
        alerts,
        stock,
        stockExclude,
        ageing,
        ageingExclude,
        soloConVentas,
        tpSolo,
        costosTp: puedeVerGanancia && costosTp && !esFuera,
        canal,
        costo,
        empresas,
        vendedores,
      }),
      // Publicidad and Costos TP are ML's: Por fuera has neither.
      ...adsRequestParams(adsPermitido ? publicidad : 'off'),
      ...tpRequestParams(tpSolo || (puedeVerGanancia && costosTp && !esFuera)),
    }),
    [
      range,
      compararCon,
      groupBy,
      dimension,
      searchQuery,
      productFilters,
      storeFilter,
      pubStatus,
      pubType,
      pubStatusExclude,
      pubTypeExclude,
      alerts,
      stock,
      stockExclude,
      ageing,
      ageingExclude,
      soloConVentas,
      publicidad,
      costosTp,
      puedeVerGanancia,
      adsPermitido,
      tpSolo,
      canal,
      costo,
      empresas,
      vendedores,
      esFuera,
      esAuditoria,
      promoAplicada,
    ],
  );

  // What the page asks with: `filterParams` once the user stopped ticking. The requests started by a click on the rows
  // (open one, find, export) use `filterParams` itself.
  const askedParams = useSettledParams(filterParams);
  const settling = askedParams !== filterParams;

  // The URL follows the view (replacing the entry: the filters are no navigation history), and a link to this page
  // followed while it is open (same route, another query) sets the view instead of being written over.
  useEffect(() => {
    // Leaving for the stock audit: writing this page's URL now would navigate back over it.
    if (auditoriaLink) return;
    const current = searchParams.toString();
    if (current !== writtenQueryRef.current) {
      writtenQueryRef.current = current;
      const view = readMetricasUrl(searchParams, { sortKeys: linkSortKeys(puedeVerGanancia), canales: canalesKey.split(','), auditoria: esAuditoria });
      setRange(view.range);
      setCompararCon(view.compararCon);
      setGroupBy(view.groupBy);
      setDimension(view.dimension);
      setSearchQuery(view.searchQuery);
      setProductFilters(view.productFilters);
      setStoreFilter(view.storeFilter);
      setPubStatus(view.pubStatus);
      setPubType(view.pubType);
      setPubStatusExclude(view.pubStatusExclude);
      setPubTypeExclude(view.pubTypeExclude);
      setAlerts(view.alerts);
      setStock(view.stock);
      setStockExclude(view.stockExclude);
      setAgeing(view.ageing);
      setAgeingExclude(view.ageingExclude);
      setSoloConVentas(view.soloConVentas);
      setSort(view.sort);
      setCanal(view.canal);
      setCosto(view.costo);
      setEmpresas(view.empresas);
      setVendedores(view.vendedores);
      setResumen(view.resumen);
      if (esAuditoria) {
        setPromoAplicada(promoAplicadaOf(searchParams));
        // As on a reload: "Sin costo" only exists with the TP costs.
        if (view.alerts.includes(SIN_COSTO)) setCostosTp(true);
      }
      setOffset(0);
      return;
    }
    const next = writeMetricasUrl({
      range,
      compararCon,
      groupBy,
      dimension,
      searchQuery,
      productFilters,
      storeFilter,
      pubStatus,
      pubType,
      pubStatusExclude,
      pubTypeExclude,
      alerts,
      stock,
      stockExclude,
      ageing,
      ageingExclude,
      soloConVentas,
      sort,
      canal,
      costo,
      empresas,
      vendedores,
      resumen,
    }, searchParams, { auditoria: esAuditoria });
    // writeMetricasUrl leaves the audit view's own param alone: it follows its state here.
    if (esAuditoria) {
      if (promoAplicada) next.set('promo_aplicada', promoAplicada);
      else next.delete('promo_aplicada');
    }
    if (next.toString() !== current) {
      writtenQueryRef.current = next.toString();
      setSearchParams(next, { replace: true });
    }
  }, [
    range,
    compararCon,
    groupBy,
    dimension,
    searchQuery,
    productFilters,
    storeFilter,
    pubStatus,
    pubType,
    pubStatusExclude,
    pubTypeExclude,
    alerts,
    stock,
    stockExclude,
    ageing,
    ageingExclude,
    soloConVentas,
    sort,
    canal,
    costo,
    empresas,
    vendedores,
    resumen,
    canalesKey,
    searchParams,
    setSearchParams,
    puedeVerGanancia,
    auditoriaLink,
    esAuditoria,
    promoAplicada,
  ]);

  // The sort follows the grouping while it is the default one: by publication, the listing type (Clásica first).
  const changeGroupBy = (value) => {
    setSort((prev) => sortOnGroupChange(prev, groupBy, value));
    setGroupBy(value);
  };

  // Por fuera has no publication view (the board answers 422) nor the ML view modes' sorts: choosing it leaves them.
  const changeCanal = (value) => {
    if (value === 'fuera') {
      if (groupBy === 'publication') changeGroupBy('product');
      setSort((prev) => (MODE_SORTS.has(prev.key) ? defaultSortFor(groupBy === 'publication' ? 'product' : groupBy) : prev));
    }
    setCanal(value);
    setOffset(0);
  };

  // Changing WHAT is filtered resets WHERE you are: page 1, nothing open.
  const withReset = (setter) => (...args) => {
    setter(...args);
    setOffset(0);
  };

  // Whether this request reads the TP costs (the toggle, or the TP-Link role's lock): the "Sin costo" filter only
  // exists then (sin-costo-filtro). The KPI's count toggles it like its chip does.
  const tpPedido = tpSolo || (puedeVerGanancia && costosTp && !esFuera);
  const toggleSinCosto = () =>
    withReset(setAlerts)(alerts.includes(SIN_COSTO) ? alerts.filter((a) => a !== SIN_COSTO) : [...alerts, SIN_COSTO]);

  // A request with TP costs the API refuses (403 without the profit view, 503 without a TP store): say why and
  // turn the toggle off, which reloads the board without them. True when it handled the failure. A `tplink.solo`
  // user has no toggle: the failure is the board's own.
  const rejectTp = useCallback((params, err) => {
    const message = params.costos_tp && !tpSolo ? tpErrorMessage(err?.response?.status) : null;
    if (!message) return false;
    setTpError(message);
    setCostosTp(false);
    setSort((prev) => withoutTpSort(prev, groupBy));
    setOffset(0);
    return true;
  }, [tpSolo, groupBy]);

  // A Total Gauss sort picked before `tplink.solo` arrived is a Total TP sort from then on: the stored key follows,
  // so the Total TP header's click flips the direction instead of starting over (set during render, no stale commit).
  // A sort by a figure the user cannot see on this channel (a link, or a switch to todo) is the default one: the API
  // answers 403 to it.
  if (ocultas.has(sort.key)) setSort(defaultSortFor(groupBy === 'publication' ? 'product' : groupBy));
  const normalizedSortKey = tpSoloSortKey(sort.key, tpSolo);
  if (normalizedSortKey !== sort.key) setSort({ ...sort, key: normalizedSortKey });
  const sortKey = normalizedSortKey;
  // Por fuera shows its Venta WITHOUT VAT unless the user turned "Con IVA" on (metricas-fuera-iva; owner: "la vista
  // default debe verse sin IVA"), a choice kept per user on the server with the board's layout. Total Gauss, costs
  // and markup are always without VAT. The Facturado column sorts by the figure it shows.
  const conIva = ivaStore.opciones?.con_iva === true;
  const sinIva = ivaAplica(canal) && !conIva;
  const requestSortKey = ivaSortKey(sortKey, sinIva);

  const pideTablero = puedeVer && verKpis && !auditoriaLink;
  const cargar = useCallback(async () => {
    if (!pideTablero) return;
    const requestId = ++latestRequestRef.current;
    boardAborterRef.current?.abort();
    const controller = new AbortController();
    boardAborterRef.current = controller;
    setLoading(true);
    setErrorKind(null);
    // The audit view shows the board's KPIs and none of its rows: the fewest it answers.
    const page = esAuditoria
      ? { limit: 1, offset: 0 }
      : {
          sort: requestSortKey,
          sort_dir: sort.desc ? 'desc' : 'asc',
          limit: isPhone ? PHONE_PAGE : allRows ? BOARD_PART : pageSize,
          offset: allRows || isPhone ? 0 : offset,
        };
    const params = { ...askedParams, ...page };
    partsRef.current = null;
    setMoreError(false);
    setLoadingMore(false);
    try {
      // The audit counts its Stock chips over its own rows (`auditFacets`).
      const { data } = await api.get('/ml-metricas/board', {
        params: esAuditoria ? params : { ...params, stock_anywhere_count: true },
        signal: controller.signal,
      });
      if (requestId !== latestRequestRef.current) return;
      if (!esAuditoria && (allRows || isPhone)) {
        const step = isPhone ? PHONE_PAGE : BOARD_PART;
        partsRef.current = { request: requestId, params, next: step, step, end: data.total ?? 0, busy: false };
      }
      setBoard(data);
      setExpanded(new Set());
      setSubRows({});
    } catch (err) {
      if (requestId !== latestRequestRef.current) return;
      if (rejectTp(params, err)) return;
      const status = err?.response?.status;
      if (status === 422) {
        const data = err.response.data;
        setRejectedMessage(data?.error?.message || data?.detail || PERIOD_LIMIT_MESSAGE);
        setErrorKind('rejected');
      } else {
        const detail = err?.response?.data?.detail;
        setForbiddenMessage(status === 403 && typeof detail === 'string' ? detail : null);
        setErrorKind(status === 403 ? 'forbidden' : 'generic');
      }
      setBoard(null);
    } finally {
      if (requestId === latestRequestRef.current) setLoading(false);
    }
  }, [pideTablero, esAuditoria, askedParams, requestSortKey, sort.desc, pageSize, allRows, isPhone, offset, rejectTp]);

  // The next part of "Todos": the same params from the next offset, its rows appended (once each, by key). The KPIs,
  // the chips and the total stay the first part's, and so do the open rows. A part of a board that is no longer the
  // current one is dropped; a failed part leaves the rows as they are and says so, and "Reintentar" asks it again.
  const loadMoreRows = useCallback(() => {
    const current = partsRef.current;
    if (!current || current.busy || current.next >= current.end || current.request !== latestRequestRef.current) return;
    current.busy = true;
    const partOffset = current.next;
    if (current.step === PHONE_PAGE) setLoadingMore(true);
    api
      .get('/ml-metricas/board', { params: { ...current.params, offset: partOffset } })
      .then(({ data }) => {
        if (current.request !== latestRequestRef.current) return;
        current.next = partOffset + current.step;
        current.busy = false;
        setMoreError(false);
        setLoadingMore(false);
        setBoard((shown) => (shown ? { ...shown, rows: appendPage(shown.rows ?? [], data?.rows ?? [], boardRowKey) } : shown));
      })
      .catch(() => {
        current.busy = false;
        if (current.request !== latestRequestRef.current) return;
        setMoreError(true);
        setLoadingMore(false);
      });
  }, []);

  // Por fuera's first board waits for the saved VAT choice (its sort and figures depend on it), so a saved Con IVA
  // never goes out sorted without VAT and flashes; a failed load counts as loaded (sin IVA). Other canals never wait.
  const esperaIva = ivaAplica(canal) && !ivaStore.loaded;
  useEffect(() => {
    if (presetEntry.pending || esperaIva || !pideTablero) return;
    if (settling) {
      // The board of the old filters is no longer wanted: drop it now, ask when the ticking stops.
      latestRequestRef.current += 1;
      boardAborterRef.current?.abort();
      setLoading(true);
      return;
    }
    cargar();
  }, [cargar, presetEntry.pending, esperaIva, pideTablero, settling]);
  useEffect(() => () => boardAborterRef.current?.abort(), []);

  // Opens or closes a row and loads what it opens into: a product's
  // publications, or the level below a node of the "Agrupado" tree. `path` is
  // the keys from the top down to the row (just its own for a top-level row);
  // `more` asks for the next page of that node.
  const toggleExpand = useCallback(
    async (row, { more = false, path = [row.key] } = {}) => {
      const id = nodeId(path);
      const isGroup = groupBy === 'group';
      if (!more) {
        setExpanded((prev) => {
          const next = new Set(prev);
          if (next.has(id)) next.delete(id);
          else next.add(id);
          return next;
        });
      }
      // A loaded (or loading) answer is reused; a FAILED one is not, so
      // collapsing and expanding again retries.
      const cached = subRows[id];
      if (!more && (expanded.has(id) || (cached && !cached.error))) return;
      // The board's request generation: `cargar` bumps it on every filter
      // change and resets the sub-rows. An answer that arrives after that
      // belongs to the OLD filters and is dropped, never cached.
      const generation = latestRequestRef.current;
      const previous = more ? cached?.rows || [] : [];
      // How many rows the SERVER has handed out (dropped repeats included).
      const fetched = more ? cached?.fetched || 0 : 0;
      const level = more ? cached?.level : undefined;
      setSubRows((prev) => ({ ...prev, [id]: { ...(more ? prev[id] : {}), loading: true, rows: previous, level } }));
      try {
        const request = isGroup
          ? api.get(GROUP_NODES_URL, {
              params: {
                ...filterParams,
                path: id,
                sort: requestSortKey,
                sort_dir: sort.desc ? 'desc' : 'asc',
                limit: GROUP_NODES_PAGE,
                offset: fetched,
              },
            })
          : api.get(`/ml-metricas/board/products/${row.product_item_id}/publications`, { params: filterParams });
        const { data } = await request;
        if (generation !== latestRequestRef.current) return;
        setSubRows((prev) => ({
          ...prev,
          [id]: {
            loading: false,
            rows: appendNew(previous, data.rows || []),
            total: data.total,
            level: data.level,
            fetched: fetched + (data.rows || []).length,
          },
        }));
      } catch (err) {
        if (generation !== latestRequestRef.current) return;
        // A TP refusal also turns "Costos TP" off (its message in the bar); the row still leaves "loading" for its
        // error note, so it never sticks there if the board reload is slow or fails.
        rejectTp(filterParams, err);
        setSubRows((prev) => ({ ...prev, [id]: { loading: false, rows: previous, level, fetched, error: true } }));
      }
    },
    [expanded, subRows, filterParams, groupBy, requestSortKey, sort.desc, rejectTp],
  );

  const handleSort = useCallback((key) => {
    setSort((prev) => ({ key, desc: prev.key === key ? !prev.desc : key !== 'title' }));
    setOffset(0);
  }, []);

  // The CSV follows the board's "Publicidad" position and "Costos TP" (filterParams carries each only when on).
  const exportParams = {
    ...filterParams,
    sort: requestSortKey,
    sort_dir: sort.desc ? 'desc' : 'asc',
    // Por fuera's file says what the screen says: its Facturado without VAT unless "Con IVA" is on.
    ...(ivaAplica(canal) && { con_iva: conIva }),
  };

  const handleExport = async () => {
    setExporting(true);
    setExportError(null);
    setSheetsNotice(null);
    try {
      await exportMetricasCsv(exportParams);
    } catch (err) {
      setExportError(err.message);
    } finally {
      setExporting(false);
    }
  };

  // The same file, as a new Google Sheet. Called straight from the click: the Google popup needs it.
  const handleSheetsExport = async () => {
    setExportingSheets(true);
    setExportError(null);
    setSheetsNotice(null);
    try {
      const { url } = await exportMetricasSheets(exportParams);
      if (url) setSheetsNotice({ url });
    } catch (err) {
      if (err.cancelled) setSheetsNotice({ text: err.message });
      else setExportError(err.message);
    } finally {
      setExportingSheets(false);
    }
  };

  const clearFilters = () => {
    const defaults = defaultView(undefined, { auditoria: esAuditoria });
    setRange(defaults.range);
    setSearchQuery('');
    setProductFilters(defaults.productFilters);
    setStoreFilter('');
    setPubStatus([]);
    setPubType([]);
    setPubStatusExclude([]);
    setPubTypeExclude([]);
    setAlerts([]);
    setStock([]);
    setStockExclude([]);
    setAgeing([]);
    setAgeingExclude([]);
    setSoloConVentas(defaults.soloConVentas);
    setEmpresas([]);
    setVendedores([]);
    setPromoAplicada('');
    setOffset(0);
  };

  // Each channel's margin needs its own profit permission (S6); ML keeps the backend's word as it always did.
  // `canSeeMargin`: Total Gauss and markup (the base margin); `margenCompleto`: the rest of the profit view.
  const canSeeMargin = Boolean(board?.can_see_margin) && (esMl || margenBasePermitido(canal, tienePermiso));
  const margenCompleto = canSeeMargin && (tpSolo || margenPermitido(canal, tienePermiso));
  // Por fuera's figures the user lacks (S3): their columns, sorts, cards and the markup alert go.
  // `kpis.ads` exists only while the board subtracts ads.
  const ads = board?.kpis?.ads ?? null;
  const adsOn = margenCompleto && ads !== null;
  // `kpis.total_tp` exists only while the board shows the TP costs.
  const tpOn = margenCompleto && Boolean(board?.kpis?.total_tp);
  // The KPI cards (and the ads block) the viewer hid, from the "Indicadores" picker; numbers and requests never change.
  // Total Gauss and markup are always in the picker; its TP, coupon and ads cards need the whole profit view.
  // The audit view's: the same ones, then its stock cards. Its KPIs count products, whatever grouping a link asks for.
  const kpiGroupBy = esAuditoria ? AUDIT_BOARD_GROUP : groupBy;
  const kpiOptions = useMemo(() => {
    const shown = verKpis
      ? metricasKpiOptions(board?.kpis, { canSeeMargin: margenCompleto, groupBy: kpiGroupBy, tpSolo }).filter((option) => !ocultas.has(option.id))
      : [];
    return esAuditoria ? [...shown, ...AUDIT_KPI_OPTIONS] : shown;
  }, [board?.kpis, margenCompleto, kpiGroupBy, tpSolo, ocultas, verKpis, esAuditoria]);
  const { isVisible: kpiVisible, pickerTable: kpiPicker } = useHiddenKpis(
    esAuditoria ? AUDIT_KPIS_STORAGE_KEY : 'metricas-ml.kpis-ocultos',
    kpiOptions,
  );
  const paneles = usePanelLayout('paneles_metricas', PANELES);
  const kpiVisibleFigura = (id) => kpiVisible(id) && !ocultas.has(id);
  // "Filas finas": the board's Sheets-like density, remembered per browser; only the look changes.
  const { dense, toggleDense } = useRowDensity('metricas-ml.filas-finas');
  const periodLabel = PERIOD_LABELS[range.filtro] || 'período';
  // The audit view's data: the page's period, search and filters (`auditFilterParams` speaks the audit's vocabulary).
  const auditSinIva = sinIva && esAuditoria;
  const auditRows = useMemo(
    () => auditRowParams(filterParams, { canSeeRowFilters: verKpis, sinIva: auditSinIva }),
    [filterParams, verKpis, auditSinIva],
  );
  const auditFilters = {
    canal,
    searchQuery,
    productFilters,
    rowParams: auditRows,
    storeFilter,
    pubStatus,
    pubType,
    pubStatusExclude,
    pubTypeExclude,
    promoAplicada,
    dateFrom: range.desde,
    dateTo: range.hasta,
  };
  // As the board, the audit waits for the remembered preset and, on Por fuera, for the saved VAT choice.
  const auditReady = esAuditoria && puedeVer && !presetEntry.pending && !esperaIva;
  const auditoria = useMetricasAuditoria({ ...auditFilters, enabled: auditReady });
  const auditFacets = useAuditFacets(auditFacetParams(auditFilters), auditReady);
  const auditIvaLabel = ivaAplica(canal) && !esperaIva ? ivaLabel(conIva) : null;
  const auditColumns = useAuditColumns({
    audit: auditoria,
    layoutStore,
    periodLabel,
    ivaLabel: auditIvaLabel,
    filterParams: presetParams,
    applyFilters: applyPresetParams,
  });
  // A layout effect: in place before any effect (the preset entry's) reads it.
  useLayoutEffect(() => {
    applyAuditPresetRef.current = auditColumns.applyPresetParams;
  });
  const shownDimension = tpSolo ? TP_SOLO_DIMENSION : dimension;
  const columnDefs = useMemo(
    // `null` while Por fuera's VAT choice is unknown: the header names neither until the layout answers.
    () =>
      buildBoardColumns({ canSeeMargin, margenCompleto, periodLabel, groupBy, dimension: shownDimension, adsOn, tpOn, tpSolo, canal, costo, conIva: esperaIva ? null : conIva }).filter(
        // The rotation figures are read with `ml_metricas.ver` (the Auditoría's own gate), which the ML board does
        // not need (the old dashboard's permission opens it too): without it they are not offered.
        (col) => !ocultas.has(col.id) && (verRotacion || !(col.id in ROTACION_OCULTAS)),
      ),
    [canSeeMargin, margenCompleto, periodLabel, groupBy, shownDimension, adsOn, tpOn, tpSolo, canal, costo, conIva, esperaIva, ocultas, verRotacion],
  );
  // The saved layout over the board's columns: the picker moves them like Publicaciones ML's (L75): every column but
  // Producto goes anywhere, out of its group too (owner 09/12), and a split group repeats its header over each run.
  // The table gets the shown ones in that order, each with its header grip.
  const boardColumns = useMemo(
    () => columnDefs.map((col) => ({ ...col, key: col.id, ...(col.id === 'producto' ? { minWidth: PRODUCT_MIN_WIDTH } : {}) })),
    [columnDefs],
  );
  const pickerColumns = useMemo(
    () => boardColumns.map((col) => ({ ...col, group: GROUP_LABELS.get(col.group) ?? null })),
    [boardColumns],
  );
  const columnLayout = layoutView(layoutStore, pickerColumns, { ...ROTACION_OCULTAS, ...CUPONES_OCULTAS });
  const visibleColumns = columnLayout.arrange(boardColumns);

  // The audit view shows the KPIs' own counts (Métricas'), but the Stock's, which are of its table's rows; on Por fuera
  // the board counts no publication, so those chips carry none (never a false 0).
  const facets = useMemo(() => {
    if (!esAuditoria) return board?.facets;
    const { stores, stores_total: total, stores_with_rows: withRows, pub_status: status, pub_type: type, ...rest } = board?.facets ?? {};
    const publicaciones = esFuera ? {} : { stores, stores_total: total, stores_with_rows: withRows, pub_status: status, pub_type: type };
    return { ...rest, ...publicaciones, stock: auditFacets.stock };
  }, [esAuditoria, esFuera, board?.facets, auditFacets.stock]);
  const hasActiveFilters = Boolean(
    range.filtro !== DEFAULT_PRESET ||
      searchQuery ||
      storeFilter ||
      productFilters.marcas.length ||
      productFilters.categorias.length ||
      productFilters.subcategorias.length ||
      productFilters.pms.length ||
      pubStatus.length ||
      pubType.length ||
      pubStatusExclude.length ||
      pubTypeExclude.length ||
      alerts.length ||
      stock.length ||
      stockExclude.length ||
      ageing.length ||
      ageingExclude.length ||
      (!esMl && (empresas.length || vendedores.length)) ||
      promoAplicada ||
      soloConVentas !== defaultView(undefined, { auditoria: esAuditoria }).soloConVentas,
  );
  const noun = { publication: 'publicaciones', group: 'grupos' }[groupBy] ?? 'productos';
  // Asking FOR stale rows (an included 31-60 or > 60 d chip) while the
  // toggle hides rows with no sale in the period mostly comes back empty:
  // say so -- never flip the toggle behind the operator's back. Excluding
  // chips or "Hasta 30 d" ask for no stale rows: no warning.
  const storeChips = buildStoreChips({ tiendas, getLabel, counts: facets?.stores, selected: storeFilter, facetExtras: false });
  const hidesStale = soloConVentas && ageing.some((bucket) => STALE_AGEING_BUCKETS.has(bucket));
  // What the screen shows: the board with the chosen Venta (`ivaView`), the same for the opened nodes' children.
  const shownBoard = useMemo(() => ivaView(board, sinIva), [board, sinIva]);
  const shownSubRows = useMemo(() => ivaSubRows(subRows, sinIva), [subRows, sinIva]);
  const rows = (!esAuditoria && shownBoard?.rows) || [];
  // The Auditoría de stock's Cobertura and Veces (metricas-rotacion L1): read only while one of them is shown.
  const rotacion = useBoardRotacion(
    rows,
    subRows,
    visibleColumns.some((col) => col.id === 'cobertura' || col.id === 'rotacion'),
  );
  const total = board?.total ?? 0;
  const freshness = timeAgo(board?.refreshed_at);
  // Todo and Por fuera also say when the last PDF came in (`kpis.fuera.ultimo_pdf`, C3).
  const ultimoPdf = board?.kpis?.fuera?.ultimo_pdf ?? null;
  const pdfStamp = formatPdfStamp(ultimoPdf?.created_at);
  let freshnessText = freshness && `actualizado ${freshness}`;
  if (canal === 'todo') freshnessText = [freshness && `ML ${freshness}`, pdfStamp && `PDF ${pdfStamp}`].filter(Boolean).join(' · ');
  if (esFuera) freshnessText = pdfStamp && [`último PDF: ${pdfStamp}`, ultimoPdf.vendedor].filter(Boolean).join(' · ');
  const recargoCheque = esFuera ? (board?.kpis?.fuera?.recargo_cheque ?? 0) : 0;
  const ventaDesconocida = esMl ? 0 : (board?.kpis?.venta_desconocida_lineas ?? 0);
  const empresaCounts = facets?.empresa_documentos ?? {};

  // The filter controls, built once: the desktop bands and the phone's filter sheet show these same elements, so
  // both screens filter exactly alike.
  // Por fuera only: the board's rows, one row per salesperson (vpf-vendedores-multi L1) or one per customer (PR2),
  // under the same filters.
  const vista = esFuera && VISTA_NOMBRES[resumen] ? resumen : '';
  // The audit's finds in its products: a brand or a category row holds many.
  const findOn = puedeVer && (esAuditoria ? auditoria.nivel === 'producto' && Boolean(auditoria.exportParams) : !isPhone && groupBy !== 'group' && !vista);
  // buscar-en-tabla: find a text in the WHOLE board (every page, every part of "Todos"), with the board's own filters
  // and sort; the page goes to the match and the table marks its row. Not in the grouped view (its rows are groups),
  // the phone cards or the summary views (no table).
  const findQuery = useMemo(
    () => ({ ...filterParams, sort: requestSortKey, sort_dir: sort.desc ? 'desc' : 'asc' }),
    [filterParams, requestSortKey, sort.desc],
  );
  const find = useTableFind({
    fetchMatches: (text) => esAuditoria ? auditoria.findRows(text) : api.get('/ml-metricas/board/find', { params: { ...findQuery, find: text } }).then(({ data }) => data),
    resetKey: JSON.stringify(esAuditoria ? auditoria.exportParams : findQuery),
    enabled: findOn,
  });
  useFindNavigation({
    marked: find.marked,
    ...(esAuditoria
      ? {
          offset: (auditoria.page - 1) * AUDIT_PAGE_SIZE,
          pageSize: AUDIT_PAGE_SIZE,
          setOffset: (start) => auditoria.setPage(start / AUDIT_PAGE_SIZE + 1),
        }
      : { offset, pageSize, setOffset }),
    ...(!esAuditoria && allRows && { loaded: rows.length, loadMore: loadMoreRows }),
  });
  const porVendedor = vista === RESUMEN_VENDEDORES;
  const vistaControl = esFuera && (
    <SegmentedControl
      label="Vista"
      options={VISTA_OPTIONS}
      value={vista}
      onChange={setResumen}
    />
  );
  // A salesperson's row opens its customers.
  const verClientes = (vendedor) => {
    withReset(setVendedores)([vendedor]);
    setResumen(RESUMEN_CLIENTES);
  };
  const resumenVendedores =
    (porVendedor && <VendedoresResumen params={askedParams} costo={costo} conIva={conIva} onVendedor={verClientes} ocultas={ocultas} />) ||
    (vista === RESUMEN_CLIENTES && (
      <ClientesResumen
        params={askedParams}
        costo={costo}
        conIva={conIva}
        ocultas={ocultas}
        // Daniela D1 "ranking por marcas" (owner L4): the page's own Marca filter, also in the ranking's bar.
        filtroMarcas={tpSolo ? undefined : { value: productFilters, onChange: withReset(setProductFilters), options: facets?.product }}
      />
    ));
  const groupControl = (
    <SegmentedControl
      label="Agrupar por"
      options={esFuera ? GROUP_OPTIONS.filter((option) => option.value !== 'publication') : GROUP_OPTIONS}
      value={groupBy}
      onChange={withReset(changeGroupBy)}
    />
  );
  const dimensionControl = groupBy === 'group' && (
    <SegmentedControl label="Dimensión" options={dimensionOptions} value={shownDimension} onChange={withReset(setDimension)} />
  );
  const adsControl = adsPermitido && (
    <AdsModeControl
      value={publicidad}
      onChange={withReset(setPublicidad)}
      tpSolo={tpSolo}
      note={canal === 'todo' ? 'Solo resta en ventas ML.' : null}
    />
  );
  const costosTpControl = puedeVerGanancia && !tpSolo && !esFuera && (
    <SwitchChip
      label="Costos TP"
      checked={costosTp}
      onChange={withReset((next) => {
        setCostosTp(next);
        if (next) setTpError(null);
        else {
          setSort((prev) => withoutTpSort(prev, groupBy));
          // "Sin costo" only exists with the TP costs: turning them off clears it.
          setAlerts((prev) => prev.filter((a) => a !== SIN_COSTO));
        }
      })}
      title="En las operaciones de la tienda TP-Link, el total, el markup y el markup c/ SO usan el costo TP; el Total TP se muestra aparte"
    />
  );
  const compareControl = (
    <SegmentedControl label="Comparar con" options={COMPARE_OPTIONS} value={compararCon} onChange={withReset(setCompararCon)} />
  );
  const storeControl = (
    <FacetChips
      label="Filtrar por tienda oficial"
      {...storeChips}
      // Without store counts no chip carries a (false) 0.
      counts={esAuditoria && !facets?.stores ? null : storeChips.counts}
      hints={storeChipHints(storeChips, facets)}
      total={facets?.stores_total}
      onChange={withReset(setStoreFilter)}
    />
  );
  const soloConVentasControl = (
    <SwitchChip
      label="Solo con ventas en el período"
      checked={soloConVentas}
      onChange={withReset(setSoloConVentas)}
      title="Muestra sólo las filas con ventas en el período elegido; sus ventanas 24h a 30D no cambian"
    />
  );
  const staleHint = hidesStale && (
    <span className={styles.toggleHint} role="status">
      Ocultando {noun} sin ventas en el período
    </span>
  );
  const stockControl = (
    <ToggleChips
      label="Filtrar por stock"
      options={STOCK_OPTIONS}
      labels={STOCK_LABELS}
      hints={STOCK_HINTS}
      counts={facets?.stock}
      selected={stock}
      excluded={stockExclude}
      onChange={withReset((nextSelected, nextExcluded) => {
        setStock(nextSelected);
        setStockExclude(nextExcluded);
      })}
    />
  );
  const ageingControl = (
    <ToggleChips
      label="Filtrar por ageing"
      options={AGEING_OPTIONS}
      labels={AGEING_LABELS}
      counts={facets?.ageing}
      selected={ageing}
      excluded={ageingExclude}
      onChange={withReset((nextSelected, nextExcluded) => {
        setAgeing(nextSelected);
        setAgeingExclude(nextExcluded);
      })}
      dotFor={(value) => AGEING_BUCKET_TONES[value]}
    />
  );
  const productControl = (
    <ProductFiltersPanel value={productFilters} onChange={withReset(setProductFilters)} options={facets?.product} hidePm={tpSolo} hideMarca={tpSolo} />
  );
  const pubStatusControl = (
    <ToggleChips
      label="Filtrar por estado de publicación"
      options={PUB_STATUS_OPTIONS}
      labels={PUB_STATUS_LABELS}
      counts={facets?.pub_status}
      selected={pubStatus}
      excluded={pubStatusExclude}
      onChange={withReset((nextSelected, nextExcluded) => {
        setPubStatus(nextSelected);
        setPubStatusExclude(nextExcluded);
      })}
      dotFor={(value) => (value === 'active' ? 'good' : null)}
    />
  );
  const pubTypeControl = (
    <ToggleChips
      label="Filtrar por tipo de publicación"
      options={PUB_TYPE_OPTIONS}
      labels={PUB_TYPE_LABELS}
      counts={facets?.pub_type}
      selected={pubType}
      excluded={pubTypeExclude}
      onChange={withReset((nextSelected, nextExcluded) => {
        setPubType(nextSelected);
        setPubTypeExclude(nextExcluded);
      })}
    />
  );
  const canalControl = canales.length > 1 && (
    <div className={styles.filterGroup}>
      <span className={styles.filterLabel}>Canal:</span>
      <SegmentedControl
        label="Canal"
        options={CANAL_OPTIONS.filter((option) => canales.includes(option.value))}
        value={canal}
        onChange={changeCanal}
      />
    </div>
  );
  // Por fuera only: its Venta without VAT by default, with VAT while on (metricas-fuera-iva).
  const ivaControl = ivaAplica(canal) && (
    <SwitchChip
      label="Con IVA"
      checked={conIva}
      onChange={(next) => ivaStore.saveOpciones({ con_iva: next })}
      title="Muestra Facturado, el ticket y las ventas sin producto con IVA. Total Gauss, costos y markup son siempre sin IVA."
    />
  );
  const costoControl = !esMl && (
    <div className={styles.costoGroup}>
      <div className={styles.filterGroup}>
        <span className={styles.filterLabel}>{esFuera ? 'Costo:' : 'Costo por fuera:'}</span>
        <SegmentedControl label="Costo por fuera" options={COSTO_OPTIONS} value={costo} onChange={withReset(setCosto)} />
      </div>
      <p className={styles.costoHint}>{COSTO_HINTS[canal]}</p>
    </div>
  );
  // Empresa and Vendedor filter the fuera lines only (README table); the counts are the board's.
  const fueraFilters = !esMl && (
    <>
      <div className={styles.filterGroup}>
        <span className={styles.filterLabel}>Empresa:</span>
        <FacetChips
          label="Empresa"
          options={facets?.empresas ?? []}
          labels={{}}
          counts={empresaCounts}
          total={Object.values(empresaCounts).reduce((sum, n) => sum + n, 0)}
          activeValue={empresas[0] ?? ''}
          onChange={withReset((value) => setEmpresas(value ? [value] : []))}
        />
      </div>
      <div className={styles.filterGroup}>
        <span className={styles.filterLabel}>Vendedor:</span>
        <VendedorFilter
          options={facets?.vendedores ?? []}
          counts={facets?.vendedor_documentos}
          value={vendedores}
          onChange={withReset(setVendedores)}
        />
      </div>
    </>
  );
  const alertChips = alertsOf(canal)
    .filter((alert) => !(esAuditoria && alert.value === SIN_PRODUCTO))
    .filter((alert) => !alert.margin || (margenCompleto && !ocultas.has('markup')))
    .filter((alert) => !alert.tp || tpPedido)
    .map(({ value, label, icon, tone }) => {
    const Icon = icon;
    const active = alerts.includes(value);
    const count = facets?.alerts?.[value];
    return (
      <button
        key={value}
        type="button"
        className={`${styles.alertChip} ${active ? styles.alertActive : ''}`}
        data-tone={tone}
        aria-pressed={active}
        onClick={() => withReset(setAlerts)(active ? alerts.filter((a) => a !== value) : [...alerts, value])}
      >
        <Icon size={12} aria-hidden="true" />
        {label}
        {count !== undefined && count !== null && ` (${formatUnits(count)})`}
      </button>
    );
  });

  const banners = (
    <>
      {errorKind === 'forbidden' && (
        <div className={styles.errorBar}>
          <ShieldAlert size={16} /> {forbiddenMessage || 'No tenés permiso para ver Métricas.'}
        </div>
      )}
      {errorKind === 'rejected' && (
        <div className={styles.errorBar} role="alert">
          <ShieldAlert size={16} /> {typeof rejectedMessage === 'string' ? rejectedMessage : PERIOD_LIMIT_MESSAGE}
        </div>
      )}
      {errorKind === 'generic' && (
        <div className={styles.errorBar}>
          <ShieldAlert size={16} /> Error al cargar las métricas.
        </div>
      )}
      {tpError && (
        <div className={styles.errorBar} role="alert">
          <ShieldAlert size={16} /> {tpError}
        </div>
      )}
      {exportError && (
        <div className={styles.errorBar} role="alert">
          <ShieldAlert size={16} /> {exportError}
        </div>
      )}
      <SheetsNotice notice={exportingSheets ? { processing: true } : sheetsNotice} onClose={() => setSheetsNotice(null)} />
    </>
  );

  if (auditoriaLink) return null;

  if (!puedeVer) {
    return (
      <div className={styles.container}>
        <div className={styles.errorBar}>
          <ShieldAlert size={16} /> {esAuditoria ? 'No tenés permiso para ver la auditoría de stock.' : 'No tenés permiso para ver Métricas.'}
        </div>
      </div>
    );
  }

  // The audit view has no phone board: it draws the desktop layout there, with its filters in the sheet too.
  if (isPhone && !esAuditoria) {
    const { chips: filterChips, count: filterCount } = activeFilterChips({
      groupBy,
      storeLabel: storeFilter ? (storeChips.labels?.[storeFilter] ?? getLabel(storeFilter)) : null,
      stock,
      stockExclude,
      ageing,
      ageingExclude,
      alerts,
      soloConVentas,
      pubStatus,
      pubStatusExclude,
      pubType,
      pubTypeExclude,
      productFilters,
    });
    const actions = [
      { label: 'Exportar CSV', busyLabel: 'Exportando…', busy: exporting, onSelect: handleExport },
      ...(sheetsEnabled
        ? [{ label: 'Exportar a Sheets', busyLabel: 'Exportando a Sheets…', busy: exportingSheets, onSelect: handleSheetsExport }]
        : []),
    ];
    const filterSheet = filtersOpen && (
      <FilterSheet onClose={() => setFiltersOpen(false)} onClear={clearFilters} applyLabel={`Ver ${formatUnits(total)} ${noun}`}>
        <SheetSection legend="Agrupar por">
          {groupControl}
          {dimensionControl}
        </SheetSection>
        {!tpSolo && <SheetSection legend="Tienda">{storeControl}</SheetSection>}
        {ivaControl && <SheetSection legend="IVA">{ivaControl}</SheetSection>}
        <SheetSection legend="Stock y ventas">
          {stockControl}
          {soloConVentasControl}
          {staleHint}
        </SheetSection>
        <SheetSection legend="Ageing">{ageingControl}</SheetSection>
        <SheetSection legend="Alertas">
          <div className={styles.filterGroup} role="group" aria-label="Alertas">
            {alertChips}
          </div>
        </SheetSection>
        <SheetFold title="Producto" hint={tpSolo ? 'Categorías, subcategorías' : 'Marcas, categorías, subcategorías, PMs'}>
          {productControl}
        </SheetFold>
        <SheetFold title="Publicación" hint="Estado y tipo (Clásica, Premium, Catálogo, Full)">
          {pubStatusControl}
          {pubTypeControl}
        </SheetFold>
        <SheetFold title="Cálculo" hint={puedeVerGanancia ? (tpSolo ? 'Publicidad, Comparar con' : 'Publicidad, Costos TP, Comparar con') : 'Comparar con'}>
          {adsControl}
          {costosTpControl}
          {compareControl}
        </SheetFold>
      </FilterSheet>
    );
    return (
      <MetricasPhone
        freshness={freshness}
        banners={banners}
        range={range}
        maxDays={MAX_PERIOD_DAYS}
        maxDaysMessage={PERIOD_LIMIT_MESSAGE}
        onRangeChange={withReset(setRange)}
        searchQuery={searchQuery}
        onSearchChange={withReset(setSearchQuery)}
        filterChips={filterChips}
        filterCount={filterCount}
        onOpenFilters={() => setFiltersOpen(true)}
        filterSheet={filterSheet}
        sortOptions={phoneSortOptions({ canSeeMargin: margenCompleto, tpOn, tpSolo }).filter((option) => !ocultas.has(option.value))}
        sort={{ key: sortKey, desc: sort.desc }}
        onSortChange={withReset(setSort)}
        actions={actions}
        kpis={shownBoard?.kpis}
        grossLabel={ivaAplica(canal) ? `Facturado ${ivaLabel(conIva)}` : undefined}
        kpiVisible={kpiVisibleFigura}
        canSeeMargin={canSeeMargin}
        tpOn={tpOn}
        tpSolo={tpSolo}
        groupBy={groupBy}
        noun={noun}
        rows={rows}
        total={total}
        withSalesCount={board?.with_sales_count ?? 0}
        loading={loading}
        errorKind={errorKind}
        expanded={expanded}
        subRows={shownSubRows}
        onToggleExpand={toggleExpand}
        onLoadMore={loadMoreRows}
        loadingMore={loadingMore}
        moreError={moreError}
        viewSwitch={vistaControl}
        summary={resumenVendedores}
      />
    );
  }

  const ageingGroup = (
    <div className={styles.filterGroup}>
      <span
        className={styles.filterLabel}
        title="Días desde la última venta (o desde que empezó la publicación, si nunca vendió)"
      >
        Ageing:
      </span>
      {ageingControl}
    </div>
  );
  const clearButton = hasActiveFilters && (
    <button type="button" className={styles.clearFilters} onClick={clearFilters}>
      <FilterX size={14} /> Limpiar filtros
    </button>
  );

  const filtrosPanel = (
    <section className={styles.filterCard} aria-label="Filtros">
      <div className={styles.filterBand}>
        {/* Todo and Por fuera: the selectors take their own row under the period, from the left (mockups 1 and 2). */}
        <div className={esMl ? styles.segments : `${styles.segments} ${styles.segmentsRow}`}>
          {canalControl}
          {costoControl}
          {ivaControl}
          <div className={styles.filterGroup}>
            <span className={styles.filterLabel}>Agrupar por:</span>
            {groupControl}
          </div>
          {groupBy === 'group' && (
            <div className={styles.filterGroup}>
              <span className={styles.filterLabel}>Dimensión:</span>
              {dimensionControl}
            </div>
          )}
          {adsControl}
          {costosTpControl}
          <div className={styles.filterGroup}>
            <span className={styles.filterLabel}>Comparar con:</span>
            {compareControl}
          </div>
        </div>
      </div>

      <div className={styles.filterBand}>
        {!esFuera && !tpSolo && (
          <div className={styles.filterGroup}>
            <span
              className={styles.filterLabel}
              title="Operaciones del período en cada tienda (la tienda oficial ACTUAL de la publicación), como en Ventas ML"
            >
              {esMl ? 'Tienda:' : 'Tienda ML:'}
            </span>
            {storeControl}
          </div>
        )}
        {canal === 'todo' && <span className={styles.divider} aria-hidden="true" />}
        {fueraFilters}
      </div>

      <div className={styles.filterBand}>
        <div className={styles.filterGroup}>
          {soloConVentasControl}
          {staleHint}
        </div>
        <div className={styles.filterGroup}>
          <span className={styles.filterLabel} title="Stock del ERP (depósito 1), el mismo que muestra Productos">
            Stock:
          </span>
          {stockControl}
        </div>
        {ageingGroup}
        {/* Por fuera has no publication band: the product filters join this one (approved mockup 2). */}
        {esFuera && (
          <div className={styles.filterGroup}>
            <span className={styles.filterLabel}>Producto:</span>
            {productControl}
          </div>
        )}
      </div>

      {!esFuera && (
        <div className={styles.filterBand}>
          <div className={styles.filterGroup}>
            <span className={styles.filterLabel}>Producto:</span>
            {productControl}
          </div>
          <span className={styles.divider} aria-hidden="true" />
          <div className={styles.filterGroup}>
            <span className={styles.filterLabel} title="Último estado informado por el ERP">
              {esMl ? 'Publicación:' : 'Publicación (solo ML):'}
            </span>
            {pubStatusControl}
            <span className={styles.subLabel}>Tipo:</span>
            {pubTypeControl}
          </div>
        </div>
      )}

      <div className={styles.filterBand}>
        <div className={styles.filterGroup} role="group" aria-label="Alertas">
          <span className={styles.filterLabel}>Alertas:</span>
          {alertChips}
          {recargoCheque > 0 && (
            <span className={styles.alertChip} data-tone="warning" role="note">
              <AlertTriangle size={12} aria-hidden="true" />
              Recargo cheque fuera de la venta: {formatSignedMoney(recargoCheque)}
            </span>
          )}
          {/* Unknown WITH VAT only: in the default sin IVA view of Por fuera their Venta is known and counted. */}
          {ventaDesconocida > 0 && !sinIva && (
            <span className={styles.alertChip} data-tone="neutral" role="note" title="Sin una alícuota de IVA conocida, su venta con IVA no suma al Facturado">
              <AlertTriangle size={12} aria-hidden="true" />
              {ventaDesconocida === 1
                ? '1 línea por fuera sin venta conocida'
                : `${formatUnits(ventaDesconocida)} líneas por fuera sin venta conocida`}
            </span>
          )}
        </div>
        <div className={styles.spacer} />
        {esFuera && <span className={styles.fueraNote}>Por fuera no tiene comisión ML ni envío: Total Gauss = venta − costo.</span>}
        {clearButton}
      </div>
    </section>
  );

  const tablaPanel = (
    <div className={styles.tablePanel}>
      {vistaControl && <div className={styles.vistaBar}>{vistaControl}</div>}

      {vista && <section className={styles.tableCard} aria-label={VISTA_NOMBRES[vista]}>{resumenVendedores}</section>}

      {!vista && (
      <section className={styles.tableCard} aria-label={`Tablero de ${noun}`} aria-busy={loading}>
        {findOn && (
          <div className={styles.findBar}>
            <TableFind find={find} />
          </div>
        )}
        <div ref={tableScrollerRef} className={styles.tableScroll} data-table-scroll>
          <BoardTable
            tpSolo={tpSolo}
            rows={rows}
            columns={visibleColumns}
            groupBy={groupBy}
            canSeeMargin={canSeeMargin}
            expanded={expanded}
            subRows={shownSubRows}
            onToggleExpand={toggleExpand}
            sort={sortKey}
            sortDesc={sort.desc}
            onSort={handleSort}
            dense={dense}
            virtualizeFrom={allRows ? VIRTUALIZE_FROM : undefined}
            onEndReached={allRows ? loadMoreRows : undefined}
            scrollerRef={tableScrollerRef}
            columnWidths={columnLayout.widths}
            onColumnResize={columnLayout.resize}
            markedKey={findOn ? find.marked?.key : undefined}
            rotacion={rotacion}
          />
        </div>
        {allRows && moreError && (
          <div className={styles.errorBar} role="alert">
            <ShieldAlert size={16} aria-hidden="true" />
            <span>No se pudieron traer más {noun}.</span>
            <button type="button" className="btn-tesla outline sm" onClick={loadMoreRows}>
              Reintentar
            </button>
          </div>
        )}
        {!loading && rows.length === 0 && !errorKind && (
          <p className={styles.empty}>No hay {noun} que coincidan con los filtros.</p>
        )}
        <div className={styles.footer}>
          <Pagination
            total={total}
            offset={offset}
            pageSize={pageSize}
            pageSizeOptions={BOARD_PAGE_SIZES}
            pageSizeLabel={boardSizeLabel}
            allRowsSize={ALL_ROWS}
            onOffsetChange={setOffset}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setOffset(0);
            }}
            summary={
              <span className={styles.summary}>
                Mostrando{' '}
                <strong>
                  {total === 0 ? 0 : allRows ? 1 : offset + 1}–{allRows ? total : Math.min(offset + pageSize, total)}
                </strong>{' '}
                de <strong>{formatUnits(total)}</strong> {noun} (
                <span className={styles.rotating}>{formatUnits(board?.with_sales_count ?? 0)}</span> con rotación en el
                período)
              </span>
            }
          />
        </div>
      </section>
      )}
    </div>
  );

  // Métricas' KPI strip, the same in both views.
  const kpiStrip = (
    <MetricasKpiStrip
      kpis={shownBoard?.kpis}
      canSeeMargin={canSeeMargin}
      groupBy={kpiGroupBy}
      loading={loading}
      tpSolo={tpSolo}
      isVisible={kpiVisibleFigura}
      canal={canal}
      costo={costo}
      conIva={conIva}
      onSinCosto={tpPedido ? toggleSinCosto : null}
      sinCostoActive={alerts.includes(SIN_COSTO)}
    />
  );
  const publicidadItem = { id: 'publicidad', label: 'Publicidad restada', node: ads?.waterfall ? <PublicidadRestada ads={ads} /> : null };
  const adsItem = { id: 'ads', label: 'Publicidad', node: adsOn && ads && kpiVisibleFigura('ads') ? <AdsKpiBlock ads={ads} /> : null };
  const sinAtribuirItem = {
    id: 'sin_atribuir',
    label: 'Publicidad sin atribuir',
    node: adsOn && ads?.unattributed ? <AdsUnattributedPanel unattributed={ads.unattributed} /> : null,
  };

  // The sales panels, the same in both views, under the same filters as the KPIs.
  const ventasItems = [
    {
      id: 'ranking_marcas',
      label: 'Ranking de marcas',
      // A `tplink.solo` user only groups by tienda: no brand ranking for them.
      node: tpSolo ? null : (
        <RankingMarcas
          params={askedParams}
          canSeeMargin={margenCompleto}
          ocultas={ocultas}
          conSellOut={Boolean(canSeeMargin && shownBoard?.kpis?.sell_in_out)}
          sinIva={sinIva}
        />
      ),
    },
    {
      id: 'ventas_dia',
      label: 'Ventas por día',
      node:
        board?.period?.date_from && shownBoard?.kpis?.gross?.series?.length ? (
          <VentasPorDiaChart
            period={board?.period}
            kpis={shownBoard?.kpis}
            canal={canal}
            conIva={conIva}
            vendedor={vendedores.length === 1 ? vendedores[0] : null}
          />
        ) : null,
    },
    // The shipping types are ML's: none por fuera, the ML sales only on Todo.
    {
      id: 'envios',
      label: 'Envíos',
      node: esFuera ? null : <MetricasEnviosPanel params={askedParams} note={esMl ? null : '· solo ventas ML'} />,
    },
  ];

  // The Auditoría view's panels (S9): the filters it applies, the KPIs (Métricas' and its stock's), the sales panels
  // and its table. Every filter drives the three; Agrupar por is the table's "Ver por". Comparar, Publicidad and Costos
  // TP are the KPIs' own. What needs Métricas' permissions is not drawn without them (Stock is the audit's own).
  // On a phone the channel stays on the page and the rest opens in Métricas' sheet, so the table is not screens below.
  const filtrosAuditoriaCelular = isPhone && (
    <section className={styles.auditPhoneFilters} aria-label="Filtros">
      {verKpis && canalControl}
      <PhoneFiltersButton
        count={
          activeFilterChips({
            groupBy: 'product',
            storeLabel: storeFilter,
            stock,
            stockExclude,
            ageing,
            ageingExclude,
            alerts,
            // Off by default here: it is counted below when it is on.
            soloConVentas: true,
            pubStatus,
            pubStatusExclude,
            pubType,
            pubTypeExclude,
            productFilters,
          }).count + [soloConVentas, promoAplicada, !esMl && empresas.length, !esMl && vendedores.length].filter(Boolean).length
        }
        onClick={() => setFiltersOpen(true)}
      />
    </section>
  );
  const promoControl = (
    <PromoAplicadaChips
      options={PROMO_APLICADA_VALUES}
      labels={PROMO_APLICADA_LABELS}
      promo={auditFacets.promo}
      loading={!auditFacets.loaded}
      activeValue={promoAplicada}
      onChange={(value) => setPromoAplicada(value)}
    />
  );
  const auditProductControl = (
    <AuditProductFilters
      value={productFilters}
      onChange={setProductFilters}
      facet={auditFacets.product}
      hidePm={tpSolo}
      hideMarca={tpSolo}
    />
  );
  const auditFilterSheet = isPhone && filtersOpen && (
    <FilterSheet
      onClose={() => setFiltersOpen(false)}
      onClear={clearFilters}
      applyLabel={auditoria.loading ? 'Ver la auditoría' : `Ver ${formatUnits(auditoria.total)} ${AUDIT_NOUNS[auditoria.nivel] ?? 'filas'}`}
    >
      {!tpSolo && <SheetSection legend={canal === 'todo' ? 'Tienda ML' : 'Tienda'}>{storeControl}</SheetSection>}
      <SheetSection legend="Promo aplicada">{promoControl}</SheetSection>
      {verKpis && !esMl && (
        <SheetSection legend="Ventas por fuera">
          {fueraFilters}
          {costoControl}
          {ivaControl}
        </SheetSection>
      )}
      <SheetSection legend={verKpis ? 'Stock y ventas' : 'Stock'}>
        {stockControl}
        {verKpis && soloConVentasControl}
        {verKpis && staleHint}
      </SheetSection>
      {verKpis && <SheetSection legend="Ageing">{ageingControl}</SheetSection>}
      {verKpis && (
        <SheetSection legend="Alertas">
          <div className={styles.filterGroup}>{alertChips}</div>
        </SheetSection>
      )}
      <SheetFold title="Producto" hint={tpSolo ? 'Categorías, subcategorías' : 'Marcas, categorías, subcategorías, PMs'}>
        {auditProductControl}
      </SheetFold>
      <SheetFold title={canal === 'todo' ? 'Publicación (solo ML)' : 'Publicación'} hint="Estado y tipo (Clásica, Premium, Catálogo, Full)">
        {pubStatusControl}
        {pubTypeControl}
      </SheetFold>
      {verKpis && (
        <SheetFold title="Cálculo" hint="Cómo se calculan los indicadores">
          {adsControl}
          {costosTpControl}
          <div className={styles.filterGroup}>
            <span className={styles.filterLabel}>Comparar con:</span>
            {compareControl}
          </div>
        </SheetFold>
      )}
    </FilterSheet>
  );
  const filtrosAuditoriaPanel = filtrosAuditoriaCelular || (
    <section className={styles.filterCard} aria-label="Filtros">
      {verKpis && (
        <div className={`${styles.filterBand} ${styles.auditControls}`}>
          {canalControl}
          {costoControl}
          {ivaControl}
          {adsControl}
          {costosTpControl}
          <div className={styles.filterGroup}>
            <span className={styles.filterLabel}>Comparar con:</span>
            {compareControl}
          </div>
        </div>
      )}
      <div className={styles.filterBand}>
        {!tpSolo && (
          <div className={styles.filterGroup}>
            <span
              className={styles.filterLabel}
              title="La tienda oficial ACTUAL de la publicación"
            >
              {canal === 'todo' ? 'Tienda ML:' : 'Tienda:'}
            </span>
            {storeControl}
          </div>
        )}
        <div className={styles.filterGroup}>
          <span className={styles.filterLabel}>Promo aplicada:</span>
          {promoControl}
        </div>
        {verKpis && fueraFilters}
      </div>
      <div className={styles.filterBand}>
        {verKpis && (
          <div className={styles.filterGroup}>
            {soloConVentasControl}
            {staleHint}
          </div>
        )}
        <div className={styles.filterGroup}>
          <span className={styles.filterLabel}>Stock:</span>
          {stockControl}
        </div>
        {verKpis && ageingGroup}
      </div>
      <div className={styles.filterBand}>
        <div className={styles.filterGroup} role="group" aria-label="Filtros de producto">
          <span className={styles.filterLabel}>Producto:</span>
          {auditProductControl}
        </div>
        <span className={styles.divider} aria-hidden="true" />
        <div className={styles.filterGroup}>
          <span className={styles.filterLabel} title="Último estado informado por el ERP">
            {canal === 'todo' ? 'Publicación (solo ML):' : 'Publicación:'}
          </span>
          {pubStatusControl}
          <span className={styles.subLabel}>Tipo:</span>
          {pubTypeControl}
        </div>
        {!verKpis && <div className={styles.spacer} />}
        {!verKpis && clearButton}
      </div>
      {verKpis && (
        <div className={styles.filterBand}>
          <div className={styles.filterGroup} role="group" aria-label="Alertas">
            <span className={styles.filterLabel}>Alertas:</span>
            {alertChips}
          </div>
          <div className={styles.spacer} />
          {clearButton}
        </div>
      )}
    </section>
  );
  const auditItems = [
    { id: 'filtros', label: 'Filtros', node: filtrosAuditoriaPanel },
    ...(adsPermitido ? [publicidadItem] : []),
    {
      id: 'kpis',
      label: 'Resumen',
      node: (
        <div className={styles.auditKpis}>
          {verKpis && kpiStrip}
          <AuditoriaValorStock audit={auditoria} isVisible={kpiVisible} />
        </div>
      ),
    },
    // The sales panels are Métricas', with its permission, under the audit's own ids.
    ...(verKpis ? ventasItems.map((item) => ({ ...item, id: AUDIT_OWN[item.id] })) : []),
    ...(adsPermitido ? [adsItem] : []),
    {
      id: 'tabla',
      label: 'Auditoría',
      node: (
        <AuditoriaTable
          audit={auditoria}
          columns={auditColumns}
          periodLabel={periodLabel}
          ivaLabel={auditIvaLabel}
          find={findOn ? find : null}
          dense={dense}
        />
      ),
    },
    ...(adsPermitido ? [sinAtribuirItem] : []),
  ];

  // The picker lists only the panels this view draws (the same layout, `paneles_metricas`).
  const pickerPaneles = {
    ...paneles,
    pickerTable: {
      getAllLeafColumns: () => {
        const columns = paneles.pickerTable.getAllLeafColumns();
        if (!esAuditoria) return columns.filter((column) => !Object.values(AUDIT_OWN).includes(column.id));
        return columns
          .filter((column) => auditItems.some((item) => item.id === column.id))
          .map((column) => ({ ...column, columnDef: { ...column.columnDef, header: auditItems.find((item) => item.id === column.id).label } }));
      },
    },
  };

  return (
    <div className={styles.container}>
      <header className={styles.header}>
        <div className={styles.headerLeft}>
          {/* One page for every channel (vpf-pdf-metricas L26 A): the subtitle names the chosen view. */}
          <h1>{esAuditoria ? 'Auditoría de stock' : 'Métricas'}</h1>
          <p className={styles.description}>{esAuditoria ? AUDITORIA_DESCRIPCION : (VISTA_DESCRIPCION[canal] ?? VISTA_DESCRIPCION.ml)}</p>
        </div>
        <div className={styles.headerActions}>
          {freshnessText && (
            <span className={styles.freshness}>
              <span className={styles.freshnessDot} aria-hidden="true" />
              {freshnessText}
            </span>
          )}
          {puedeSubirPdf && !esAuditoria && (
            <button
              type="button"
              className="btn-tesla outline sm"
              aria-haspopup="dialog"
              aria-expanded={subirPdfAbierto}
              onClick={() => setSubirPdfAbierto(true)}
            >
              <Upload size={14} />
              Subir PDF de ventas
            </button>
          )}
          {esAuditoria ? (
            <AuditColumnTools presets={presets} columns={auditColumns} />
          ) : (
            <>
              <PresetMenu
                presets={presets}
                view={columnLayout}
                presetParams={presetParams}
                applyPresetParams={applyPresetParams}
                normalizeParams={normalizeMetricasPresetParams}
                canShare={tienePermiso(SHARED_PRESETS_PERMISSION)}
              />
              <ColumnPicker table={columnLayout.pickerTable} onReorder={columnLayout.reorder} onReset={columnLayout.reset} />
            </>
          )}
          <ColumnPicker table={kpiPicker} label="Indicadores" icon={Gauge} groupLabel="Elegir indicadores visibles" />
          <PanelesPicker paneles={pickerPaneles} />
          <button type="button" className={`btn-tesla outline sm ${styles.densityToggle}`} aria-pressed={dense} onClick={toggleDense}>
            <Rows4 size={14} />
            Filas finas
          </button>
          {!esAuditoria && (
            <>
              <button type="button" className="btn-tesla outline sm" onClick={handleExport} disabled={exporting}>
                <Download size={14} />
                {exporting ? 'Exportando…' : 'Exportar CSV'}
              </button>
              {sheetsEnabled && (
                <button type="button" className="btn-tesla outline sm" onClick={handleSheetsExport} disabled={exportingSheets}>
                  <FileSpreadsheet size={14} />
                  {exportingSheets ? 'Exportando a Sheets…' : 'Exportar a Sheets'}
                </button>
              )}
            </>
          )}
        </div>
      </header>

      {banners}

      <MetricasTopBar
        dates={
          <DateRangeFilter
            fechaDesde={range.desde}
            fechaHasta={range.hasta}
            filtroActivo={range.filtro}
            maxDays={MAX_PERIOD_DAYS}
            maxDaysMessage={PERIOD_LIMIT_MESSAGE}
            onChange={({ desde, hasta, filtro }) => withReset(setRange)({ desde, hasta, filtro })}
          />
        }
        search={
          <SearchInput
            value={searchQuery}
            onChange={withReset(setSearchQuery)}
            debounce={400}
            inputClassName={topBarStyles.searchInput}
            placeholder={esFuera ? 'Buscar producto o SKU/EAN' : 'Buscar título, MLA, SKU/EAN o producto'}
          />
        }
      />

      <PanelStack
        paneles={paneles}
        items={esAuditoria ? auditItems : [
          { id: 'filtros', label: 'Filtros', node: filtrosPanel },
          publicidadItem,
          { id: 'kpis', label: 'Resumen', node: kpiStrip },
          ...ventasItems,
          adsItem,
          { id: 'tabla', label: 'Tablero', node: tablaPanel },
          sinAtribuirItem,
        ]}
      />
      {esAuditoria && auditFilterSheet}
      {subirPdfAbierto && !esAuditoria && (
        <SubirPdfModal isOpen onClose={() => setSubirPdfAbierto(false)} onCargado={() => cargar()} />
      )}
    </div>
  );
}
