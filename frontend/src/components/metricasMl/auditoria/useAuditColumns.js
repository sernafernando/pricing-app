import { useMemo } from 'react';
import { layoutView } from '../../../hooks/useColumnLayout';
import { auditColumnLayout } from './auditOptions';
import { AUDIT_LEVELS, AUDIT_SORTS, DEFAULT_AUDIT_SORT, normalizeAuditPresetParams } from './auditParams';

// Every audit column may hide: none starts hidden.
const NO_HIDDEN_COLUMNS = {};

const NO_FILTERS = {};

/**
 * The audit's column layout over a layout store of its view (`useLayoutStore('auditoria')`, the page's): the columns
 * the viewer may see (`periodLabel` names the period's figures, `ivaLabel` Por fuera's Facturado), the saved layout over
 * them, and what a preset keeps besides the columns: the level, the sort and the page's filters (`filterParams`, the
 * URL's; `applyFilters` replaces them). The page's header pickers and `AuditoriaTable` both read it.
 */
export default function useAuditColumns({ audit, layoutStore, periodLabel = null, ivaLabel = null, filterParams = NO_FILTERS, applyFilters }) {
  const { canSeeSales, canSeeMargin } = audit;
  const meta = useMemo(() => auditColumnLayout({ canSeeSales, canSeeMargin, periodLabel, ivaLabel }), [canSeeSales, canSeeMargin, periodLabel, ivaLabel]);
  const columnLayout = useMemo(() => layoutView(layoutStore, meta, NO_HIDDEN_COLUMNS), [layoutStore, meta]);
  const presetParams = { ...filterParams, nivel: audit.nivel, orden: audit.sort.key, dir: audit.sort.dir };
  const applyPresetParams = (params, options) => {
    const { nivel, orden, dir, ...filters } = normalizeAuditPresetParams(params);
    audit.setNivel(nivel ?? AUDIT_LEVELS[0]);
    audit.setSortTo(orden ? { key: orden, dir: dir || AUDIT_SORTS[orden] } : DEFAULT_AUDIT_SORT);
    applyFilters?.(filters, options);
  };
  return { columnLayout, presetParams, applyPresetParams };
}
