import { useState } from 'react';
import { Download } from 'lucide-react';
import { usePermisos } from '../../../contexts/PermisosContext';
import { useLayoutStore } from '../../../hooks/useColumnLayout';
import ColumnPicker from '../../ventasMl/ColumnPicker';
import { TableFind } from '../../kit';
import Pagination from '../../ventasMl/Pagination';
import PresetMenu from '../../publicacionesMl/presets/PresetMenu';
import usePresets from '../../publicacionesMl/presets/usePresets';
import AuditLevelBar from './AuditLevelBar';
import StockAuditTable from './StockAuditTable';
import useAuditColumns from './useAuditColumns';
import {
  AUDIT_LEVELS,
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
 * permission). A preset keeps the columns, the level, the sort and the page's filters. `audit` is `useMetricasAuditoria`'s;
 * `find` (`useTableFind`'s) draws "Buscar en la tabla", `dense` the "Filas finas".
 */
const SHARED_PRESETS_PERMISSION = 'ml_publicaciones.presets_compartidos';
// What a row of the audit is at each level (auditoria-stock-niveles S1), for the pager's "de N …".
const LEVEL_UNITS = { marca: 'marcas', categoria: 'categorías', producto: 'productos' };

/** The presets menu and the columns picker of the audit's layout: the page's header when the audit is a view of
 * Métricas, the table's own bar when it stands alone. */
export function AuditColumnTools({ presets, columns }) {
  const { tienePermiso } = usePermisos();
  const { columnLayout, presetParams, applyPresetParams } = columns;
  return (
    <>
      <PresetMenu
        presets={presets}
        view={columnLayout}
        presetParams={presetParams}
        applyPresetParams={applyPresetParams}
        normalizeParams={normalizeAuditPresetParams}
        canShare={tienePermiso(SHARED_PRESETS_PERMISSION)}
      />
      <ColumnPicker table={columnLayout.pickerTable} onReorder={columnLayout.reorder} onReset={columnLayout.reset} />
    </>
  );
}

/** With its own `columnLayout` (the page's, whose header holds the pickers) the table draws no column tools; alone it
 * reads and shows the audit's layout itself. */
export default function AuditoriaTable({ columns, ...props }) {
  return columns ? <AuditoriaTableView columns={columns} {...props} /> : <StandaloneAuditoriaTable {...props} />;
}

function StandaloneAuditoriaTable(props) {
  const layoutStore = useLayoutStore(AUDITORIA_LAYOUT_VISTA);
  const presets = usePresets(AUDITORIA_LAYOUT_VISTA);
  const columns = useAuditColumns({ audit: props.audit, layoutStore, periodLabel: props.periodLabel });
  return <AuditoriaTableView columns={columns} tools={<AuditColumnTools presets={presets} columns={columns} />} {...props} />;
}

function AuditoriaTableView({ audit, columns, tools = null, onSelectItem, emptyMessage, periodLabel, ivaLabel, find = null, dense = false }) {
  const { canSeeSales, canSeeMargin } = audit;
  const { columnLayout } = columns;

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
          {find && <TableFind find={find} />}
          {tools}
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
        periodLabel={periodLabel}
        ivaLabel={ivaLabel}
        dense={dense}
        markedProduct={find?.marked?.key}
        onColumnResize={columnLayout.resize}
        nivel={audit.nivel}
        onDrill={(drill) => audit.setDrill(drill)}
        sort={sort}
        onSort={(key) => audit.setSort(key)}
        onSelectItem={(item) => (onSelectItem ?? openAuditPublication)(item)}
        offset={0}
        emptyMessage={emptyMessage ?? (audit.loading ? 'Cargando…' : auditEmptyMessage(audit.exportParams))}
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
