import { useMemo, useState } from 'react';
import { Download } from 'lucide-react';
import { usePermisos } from '../../../contexts/PermisosContext';
import { layoutView, useLayoutStore } from '../../../hooks/useColumnLayout';
import ColumnPicker from '../../ventasMl/ColumnPicker';
import Pagination from '../../ventasMl/Pagination';
import PresetMenu from '../../publicacionesMl/presets/PresetMenu';
import usePresets from '../../publicacionesMl/presets/usePresets';
import AuditLevelBar from './AuditLevelBar';
import StockAuditTable from './StockAuditTable';
import { auditColumnLayout } from './auditOptions';
import {
  AUDIT_LEVELS,
  AUDIT_SORTS,
  AUDITORIA_LAYOUT_VISTA,
  auditEmptyMessage,
  normalizeAuditPresetParams,
  openAuditPublication,
} from './auditParams';
import { AUDIT_PAGE_SIZE } from './useMetricasAuditoria';
import { exportAuditoriaStockExcel } from './exportStockAudit';
import styles from './StockAudit.module.css';

/**
 * The Auditoría's table in Métricas ML (metricas-auditoria S5: "TODA la tabla de auditoría, tal cual existe hoy"):
 * "Ver por" (brand, category, product) and its drill, the tree table with every column it had except Rotación
 * (veces), and its column system: the columns picker, the presets and the widths, saved per user under the `auditoria`
 * layout (the same one Publicaciones ML's audit used, so each user's columns carry over; it needs the audit
 * permission). A preset keeps the columns, the level and the sort. `audit` is `useMetricasAuditoria`'s.
 */
// Every audit column may hide: none starts hidden.
const NO_HIDDEN_COLUMNS = {};
const SHARED_PRESETS_PERMISSION = 'ml_publicaciones.presets_compartidos';
// What a row of the audit is at each level (auditoria-stock-niveles S1), for the pager's "de N …".
const LEVEL_UNITS = { marca: 'marcas', categoria: 'categorías', producto: 'productos' };

export default function AuditoriaTable({ audit, onSelectItem, emptyMessage }) {
  const { tienePermiso } = usePermisos();
  const { canSeeSales, canSeeMargin } = audit;
  const layoutStore = useLayoutStore(AUDITORIA_LAYOUT_VISTA);
  const presets = usePresets(AUDITORIA_LAYOUT_VISTA);
  const meta = useMemo(() => auditColumnLayout({ canSeeSales, canSeeMargin }), [canSeeSales, canSeeMargin]);
  const columnLayout = useMemo(() => layoutView(layoutStore, meta, NO_HIDDEN_COLUMNS), [layoutStore, meta]);

  const presetParams = { nivel: audit.nivel, orden: audit.sort.key, dir: audit.sort.dir };
  const applyPresetParams = (params) => {
    const saved = normalizeAuditPresetParams(params);
    audit.setNivel(saved.nivel ?? AUDIT_LEVELS[0]);
    if (saved.orden) audit.setSortTo({ key: saved.orden, dir: saved.dir || AUDIT_SORTS[saved.orden] });
  };

  // "Ver por" speaks the URL's shape (`nivel` '' is Marca); here it is the hook's own state.
  const levelFilters = { nivel: audit.nivel, ...audit.drill };
  const onLevelChange = ({ nivel, grupo_marca = '', grupo_categoria = '' }) =>
    audit.setDrill({ nivel: nivel || AUDIT_LEVELS[0], grupo_marca, grupo_categoria });

  const sort = { ...audit.sort, keys: [audit.sort] };
  // "Exportar" (auditoria-stock L7): every row of the audit, with its filters, level and sort, as an Excel workbook.
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState(null);
  const handleExport = async () => {
    setExporting(true);
    setExportError(null);
    try {
      await exportAuditoriaStockExcel(audit.exportParams);
    } catch (err) {
      setExportError(err.message);
    } finally {
      setExporting(false);
    }
  };
  return (
    <div className={styles.auditoria}>
      <div className={styles.auditoriaBar}>
        <AuditLevelBar filters={levelFilters} onChange={onLevelChange} names={audit.data?.grupo_nombres} />
        <div className={styles.auditoriaTools}>
          <PresetMenu
            presets={presets}
            view={columnLayout}
            presetParams={presetParams}
            applyPresetParams={applyPresetParams}
            normalizeParams={normalizeAuditPresetParams}
            canShare={tienePermiso(SHARED_PRESETS_PERMISSION)}
          />
          <ColumnPicker table={columnLayout.pickerTable} onReorder={columnLayout.reorder} onReset={columnLayout.reset} />
          <button
            type="button"
            className="btn-tesla outline sm"
            aria-label={exporting ? 'Exportando…' : 'Exportar Excel'}
            title="Exportar a Excel"
            onClick={handleExport}
            disabled={exporting || !audit.exportParams}
          >
            <Download size={14} />
            {exporting ? 'Exportando…' : 'Exportar'}
          </button>
        </div>
      </div>
      {exportError && (
        <div className={styles.error} role="alert">
          {exportError}
        </div>
      )}
      <StockAuditTable
        audit={audit}
        canSeeSales={canSeeSales}
        canSeeMargin={canSeeMargin}
        arrange={columnLayout.arrange}
        columnWidths={columnLayout.widths}
        onColumnResize={columnLayout.resize}
        nivel={audit.nivel}
        onDrill={(drill) => audit.setDrill(drill)}
        sort={sort}
        onSort={(key) => audit.setSort(key)}
        onSelectItem={(item) => (onSelectItem ?? openAuditPublication)(item)}
        offset={0}
        emptyMessage={emptyMessage ?? (audit.loading ? 'Cargando…' : auditEmptyMessage(Boolean(audit.exportParams?.ocultar_sin_stock)))}
      />
      <Pagination
        total={audit.total}
        summary={
          <span>
            mostrando {audit.total === 0 ? 0 : (audit.page - 1) * AUDIT_PAGE_SIZE + 1}-
            {Math.min(audit.page * AUDIT_PAGE_SIZE, audit.total)} de {audit.total} {LEVEL_UNITS[audit.nivel]}
          </span>
        }
        offset={(audit.page - 1) * AUDIT_PAGE_SIZE}
        pageSize={AUDIT_PAGE_SIZE}
        pageSizeOptions={[AUDIT_PAGE_SIZE]}
        onOffsetChange={(offset) => audit.setPage(Math.floor(offset / AUDIT_PAGE_SIZE) + 1)}
        onPageSizeChange={() => {}}
      />
    </div>
  );
}
