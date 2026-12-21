import { useMemo } from 'react';
import { layoutView } from '../../../hooks/useColumnLayout';
import { auditColumnLayout } from './auditOptions';
import { AUDIT_LEVELS, AUDIT_SORTS, normalizeAuditPresetParams } from './auditParams';

// Every audit column may hide: none starts hidden.
const NO_HIDDEN_COLUMNS = {};

/**
 * The audit's column layout over a layout store of its view (`useLayoutStore('auditoria')`, the page's): the columns
 * the viewer may see (`periodLabel` names the period's figures), the saved layout over them, and what a preset keeps
 * besides the columns (the level and the sort). The page's header pickers and `AuditoriaTable` both read it.
 */
export default function useAuditColumns({ audit, layoutStore, periodLabel = null }) {
  const { canSeeSales, canSeeMargin } = audit;
  const meta = useMemo(() => auditColumnLayout({ canSeeSales, canSeeMargin, periodLabel }), [canSeeSales, canSeeMargin, periodLabel]);
  const columnLayout = useMemo(() => layoutView(layoutStore, meta, NO_HIDDEN_COLUMNS), [layoutStore, meta]);
  const presetParams = { nivel: audit.nivel, orden: audit.sort.key, dir: audit.sort.dir };
  const applyPresetParams = (params) => {
    const saved = normalizeAuditPresetParams(params);
    audit.setNivel(saved.nivel ?? AUDIT_LEVELS[0]);
    if (saved.orden) audit.setSortTo({ key: saved.orden, dir: saved.dir || AUDIT_SORTS[saved.orden] });
  };
  return { columnLayout, presetParams, applyPresetParams };
}
