import { useEffect, useMemo, useRef, useState } from 'react';
import { publicacionesMlAPI } from '../../../services/api';
import { usePermisos } from '../../../contexts/PermisosContext';
import { appendPage } from '../../../utils/appendPage';
import { flattenAudit, needsBranch } from './stockAuditRows';
import {
  AUDIT_LEVELS,
  auditFilterParams,
  auditPermissions,
  auditPublicationParams,
  buildAuditoriaParams,
  effectiveAuditSort,
  nextAuditSort,
} from './auditParams';

// The rows of one page of the audit, and of a category's products or a product's publications at a time ("Ver más").
export const AUDIT_PAGE_SIZE = 50;
const BRANCH_PAGE = 100;

/** A group's products: the audit at the product level inside the group (its `grupo`), with the page's filters and sort. */
function groupProductsParams(listParams, grupo, offset) {
  const { limit, offset: listOffset, grupo_marca, grupo_categoria, ...params } = listParams;
  void limit, listOffset, grupo_marca, grupo_categoria;
  const drill = {};
  if (grupo?.marca) drill.grupo_marca = grupo.marca;
  if (grupo?.categoria) drill.grupo_categoria = grupo.categoria;
  return { ...params, ...drill, nivel: 'producto', limit: BRANCH_PAGE, offset };
}

/** A product's or a variant's publications: `/view/items` with the node's `params`, by listing type (Clásica first). */
function publicationsParams(options, node, offset) {
  // The publications follow the page's period too: their figures are the same as their product's.
  const { date_from, date_to } = auditFilterParams(options);
  const period = { ...(date_from && { date_from }), ...(date_to && { date_to }) };
  return { ...auditPublicationParams(options), ...period, ...node.params, orden: 'tipo,actividad', dir: 'asc,desc', limit: BRANCH_PAGE, offset };
}

const NO_ROW_PARAMS = {};
const NO_DRILL = { grupo_marca: '', grupo_categoria: '' };

/**
 * The Auditoría of Métricas ML (metricas-auditoria S1-S6): one page of `GET /view/stock-audit` (rows, KPIs, the BNA
 * rate) for Métricas' period, search, product, store and publication filters (`auditFilterParams`), the sales channel (`canal`) and
 * Métricas' row filters (`rowParams`, `auditRowParams`' answer), plus the audit's own level ("Ver por"), drill, sort and page, kept here. A row the user opens brings what it holds: a
 * category its products, a product or a variant its publications. Changing any filter goes back to page 1 and closes
 * the opened rows; an answer to an older request is dropped (and its request aborted).
 *
 * Returns `{ data, rows, loading, error, total, toggle, loadMore, reload, findRows, sort, setSort, page, setPage, nivel,
 * setNivel, drill, setDrill }`; `sort` is `{ key, dir }` as the table header reads it.
 */
export default function useMetricasAuditoria({
  canal = 'ml',
  searchQuery = '',
  productFilters = {},
  rowParams = NO_ROW_PARAMS,
  storeFilter = '',
  pubStatus,
  pubType,
  pubStatusExclude,
  pubTypeExclude,
  promoAplicada = '',
  dateFrom = '',
  dateTo = '',
  enabled = true,
}) {
  const { tienePermiso } = usePermisos();
  // What the request may sort by follows the channel, as the backend gates it (`auditPermissions`); what the table
  // shows is the answer's own word once there is one (below).
  const asked = auditPermissions(canal, tienePermiso);
  // A publication's shipping split is Métricas ML's (`ml_metricas.ver`), whatever the channel.
  const mlSales = tienePermiso('ml_metricas.ver');
  const filterOptions = useMemo(
    () => ({
      canal,
      searchQuery,
      productFilters,
      rowParams,
      storeFilter,
      pubStatus,
      pubType,
      pubStatusExclude,
      pubTypeExclude,
      promoAplicada,
      dateFrom,
      dateTo,
    }),
    [canal, searchQuery, productFilters, rowParams, storeFilter, pubStatus, pubType, pubStatusExclude, pubTypeExclude, promoAplicada, dateFrom, dateTo],
  );
  const filterKey = JSON.stringify(auditFilterParams(filterOptions));
  const [view, setView] = useState({ filterKey, nivel: AUDIT_LEVELS[0], drill: NO_DRILL, sort: null, page: 1, expanded: [] });
  // New filters: page 1, nothing open (the level and the sort stay).
  const current = view.filterKey === filterKey ? view : { ...view, filterKey, drill: NO_DRILL, page: 1, expanded: [] };
  if (current !== view) setView(current);

  const permissions = asked;
  const sort = effectiveAuditSort(current.sort, permissions);
  const params = enabled
    ? buildAuditoriaParams(filterOptions, {
        nivel: current.nivel,
        drill: current.drill,
        sort,
        permissions,
        limit: AUDIT_PAGE_SIZE,
        offset: (current.page - 1) * AUDIT_PAGE_SIZE,
      })
    : null;
  const listKey = params ? JSON.stringify(params) : '';
  const [state, setState] = useState({ data: null, loading: enabled, error: null });
  const [branches, setBranches] = useState({});
  const [reloadToken, setReloadToken] = useState(0);
  const generation = useRef(0);
  const aborter = useRef(null);
  useEffect(() => () => aborter.current?.abort(), []);
  const requested = useRef(new Set());
  const latest = useRef({ listKey, filterOptions });
  useEffect(() => {
    latest.current = { listKey, filterOptions };
  }, [listKey, filterOptions]);
  const expanded = new Set(current.expanded);

  useEffect(() => {
    generation.current += 1;
    const mine = generation.current;
    aborter.current?.abort();
    const controller = new AbortController();
    aborter.current = controller;
    requested.current = new Set();
    setBranches({});
    if (!listKey) return;
    setState((prev) => ({ ...prev, loading: true, error: null }));
    // Through a promise, so an `api` that answers nothing (a screen's test mock) is a failed read, never a crash.
    Promise.resolve()
      .then(() => publicacionesMlAPI.stockAudit(JSON.parse(listKey), { signal: controller.signal }))
      .then((response) => {
        if (mine === generation.current) setState({ data: response.data, loading: false, error: null });
      })
      .catch((error) => {
        if (mine === generation.current) setState({ data: null, loading: false, error });
      });
  }, [listKey, reloadToken]);

  const fetchBranch = (key, row, offset) => {
    const mine = generation.current;
    requested.current.add(key);
    setBranches((all) => ({
      ...all,
      [key]: { items: [], total: 0, ...all[key], row, status: offset === 0 ? 'loading' : 'more', error: null },
    }));
    const { listKey: currentList, filterOptions: options } = latest.current;
    const config = { signal: aborter.current?.signal };
    const request =
      row.type === 'group'
        ? publicacionesMlAPI
            .stockAudit(groupProductsParams(JSON.parse(currentList || '{}'), row.node.grupo, offset), config)
            .then((response) => ({ items: response.data?.rows ?? [], total: response.data?.total ?? 0 }))
        : publicacionesMlAPI
            .items({ ...publicationsParams(options, row.node, offset), ...(mlSales ? { desglose_envio: true } : {}) }, config)
            .then((response) => ({ items: response.data?.items ?? [], total: response.data?.total ?? 0 }));
    request
      .then(({ items, total }) => {
        if (mine !== generation.current) return;
        setBranches((all) => ({
          ...all,
          [key]: { ...all[key], status: 'ready', items: offset === 0 ? items : appendPage(all[key].items, items), total },
        }));
      })
      .catch((error) => {
        if (mine === generation.current) setBranches((all) => ({ ...all, [key]: { ...all[key], status: 'error', error } }));
      });
  };

  const data = state.data;
  // What the table shows: the answer's own word (the backend's gate of its channel), the permissions until there is one.
  const canSeeSales = data ? Boolean(data.can_see_sales) : asked.canSeeSales;
  const canSeeMargin = data ? Boolean(data.can_see_margin) : asked.canSeeMargin;
  // The branches effect reads the latest `fetchBranch` (a new function each render) without running on every render.
  const fetchBranchRef = useRef(fetchBranch);
  useEffect(() => {
    fetchBranchRef.current = fetchBranch;
  }, [fetchBranch]);
  const rows = flattenAudit(data?.rows ?? [], expanded, branches);
  const openKey = current.expanded.join('\n');

  useEffect(() => {
    for (const row of flattenAudit(data?.rows ?? [], new Set(openKey ? openKey.split('\n') : []), branches)) {
      if (row.expanded && needsBranch(row) && !branches[row.pathKey] && !requested.current.has(row.pathKey)) {
        fetchBranchRef.current(row.pathKey, row, 0);
      }
    }
  }, [data, openKey, branches]);

  const update = (changes) => setView((prev) => ({ ...prev, ...changes }));

  const toggle = (row) => {
    const key = row.pathKey;
    const next = new Set(expanded);
    if (!next.delete(key)) {
      next.add(key);
      const loaded = branches[key];
      if (loaded && loaded.status === 'error' && loaded.items.length === 0) fetchBranch(key, row, 0);
    }
    update({ expanded: [...next] });
  };

  const loadMore = (key) => {
    const branch = branches[key];
    if (branch) fetchBranch(key, branch.row, branch.items.length);
  };

  // The workbook's query (auditoria-stock L7): the same audit, every row (no page).
  const exportParams = params ? (({ limit, offset, ...rest }) => (void limit, void offset, rest))(params) : null;

  return {
    exportParams,
    // buscar-en-tabla: where the products matching `text` sit in the whole list (`{ total, matches }`); by product only.
    findRows: (text) => publicacionesMlAPI.stockAudit({ ...exportParams, find: text }).then((response) => response.data.find),
    canSeeSales,
    canSeeMargin,
    data,
    rows,
    loading: state.loading,
    error: state.error,
    total: data?.total ?? 0,
    toggle,
    loadMore,
    reload: () => setReloadToken((token) => token + 1),
    sort,
    // A header click: the column's own direction first, the same column flips; back to page 1, nothing open.
    setSort: (key) => update({ sort: nextAuditSort(sort, key), page: 1, expanded: [] }),
    // A preset's sort, as saved.
    setSortTo: (next) => update({ sort: next, page: 1, expanded: [] }),
    page: current.page,
    setPage: (page) => update({ page, expanded: [] }),
    nivel: current.nivel,
    // "Ver por": another level leaves any drill.
    setNivel: (nivel) => update({ nivel, drill: NO_DRILL, page: 1, expanded: [] }),
    drill: current.drill,
    // A brand or a category opened as the next level, or the way back (`{ nivel?, grupo_marca, grupo_categoria }`).
    setDrill: ({ nivel, ...drill }) =>
      update({ ...(nivel ? { nivel } : {}), drill: { ...NO_DRILL, ...drill }, page: 1, expanded: [] }),
  };
}
