/**
 * The new Tienda table ("Vista nueva", the default, tienda-a-pubml S7/S8): the kit's TableShell with Tienda's columns in
 * groups, the page's server sort (Shift+click adds a column), its selection and its row colors. Above it, the view's
 * own tools, the way Métricas ML mounts them: presets (vista `tienda`), the column picker (shown columns, order and
 * widths saved per user on the server) and "Filas finas". The page keeps every other piece (stats, filters,
 * pagination, selection bar, modals) and feeds this table the same state; a preset sets the page's own filters.
 *
 * Everything here lives only while the new view is on: the old table asks for no layout and no presets.
 */
import { useEffect } from 'react';
import { createPortal } from 'react-dom';
import { Rows4 } from 'lucide-react';
import { ColumnPicker, SplitPanelLayout, TableShell } from '../kit';
import PresetMenu from '../publicacionesMl/presets/PresetMenu';
import usePresets from '../publicacionesMl/presets/usePresets';
import usePresetEntry from '../publicacionesMl/presets/usePresetEntry';
import { layoutView, useLayoutStore } from '../../hooks/useColumnLayout';
import useRowDensity from '../../hooks/useRowDensity';
import { normalizeTiendaPresetParams } from '../../hooks/useTiendaFilters';
import { buildTiendaColumns, columnasNavegablesDe } from './tiendaColumns';
import { columnasDeSpecs, conSpoiler } from './catalogoEquipos';
import { tonoDeFila } from './tiendaCellUtils';
import TiendaTarjetas from './TiendaTarjetas';
import styles from './TiendaTabla.module.css';

// Long pages ("Todos") render only the rows in view.
const VIRTUALIZE_FROM = 200;
// The view's layout and presets on the server (`ml_publications_presets`, P1).
const TIENDA_VISTA = 'tienda';
const DENSITY_KEY = 'tienda.densidad';
// The same subtle buttons as the page's toolbar (Exportar, Calcular Web Transf.).
const TOOL_BUTTON = 'btn-tesla outline-subtle-primary sm';
// The column picker's defaults ("Predeterminado"): the instalments are listed but off until the user turns them on.
const CUOTAS_OCULTAS = Object.fromEntries(['3', '6', '9', '12'].map((n) => [`precio_${n}_cuotas`, false]));

/** The page's `[{columna, direccion}]` as TableShell's sort: the first column leads, `keys` numbers them all. */
function sortDeOrden(ordenColumnas) {
  if (!ordenColumnas?.length) return undefined;
  const keys = ordenColumnas.map((o) => ({ key: o.columna, dir: o.direccion }));
  return { ...keys[0], keys };
}

/**
 * The Notebooks / PCs views (catalogo-notebooks-pcs L3): the spec columns right after Descripción (or after the first
 * column when it is hidden), the item base's spoiler in the Código cell, and no header sort (the rows keep the
 * catalog's base -> variants order). The column picker keeps deciding the Tienda columns; the specs are always shown.
 */
function conEquipos(columnas, equipos) {
  const specs = columnasDeSpecs(equipos.columnas);
  const tienda = columnas.map((c) => ({
    ...(c.key === 'codigo' ? conSpoiler(c, equipos.onAlternar) : c),
    sortable: false,
  }));
  const despues = Math.max(tienda.findIndex((c) => c.key === 'descripcion'), 0) + 1;
  return [...tienda.slice(0, despues), ...specs, ...tienda.slice(despues)];
}

/** A variant row sits one level under its base. */
const profundidadEquipo = (fila) => (fila._equipo && !fila._equipo.esBase ? 1 : 0);

/**
 * A click on a row opens its panel, except on a price cell: there the click is the price's (its inline editor, as in
 * today's table). Any other cell (code, description, brand, stock, costs) or the keyboard's `P` opens the panel.
 */
function abrirFila(producto, event, onAbrirFila) {
  if (event?.type === 'click' && event.target.closest?.('.tienda-nav-cell')) return;
  onAbrirFila(producto);
}

/**
 * @param {object} props
 * @param {Array<object>} props.productos
 * @param {boolean} props.loading The page is asking for the rows: the tools stay, the table waits.
 * @param {Array<{columna: string, direccion: 'asc'|'desc'}>} props.ordenColumnas
 * @param {(columna: string, event: import('react').MouseEvent) => void} props.onOrdenar The page's ordering handler.
 * @param {object} props.ctx See `buildTiendaColumns`.
 * @param {Record<string, string>} props.presetParams The page's filter params of the URL (`useTiendaFilters`).
 * @param {(params: Record<string, string>) => void} props.aplicarPresetParams Sets the page's filters from them.
 * @param {boolean} props.puedeCompartirPresets `tienda.presets_compartidos`: saving a shared preset is offered.
 * @param {(columnas: string[]) => void} [props.onColumnasNavegables] The keyboard's price columns (names as
 *   `useTiendaKeyboard` knows them), in the order shown; called again when the picker changes them.
 * @param {(pendiente: boolean) => void} [props.onPresetPendiente] Told while the remembered preset may still set the
 *   page's filters: the page holds its listing until then, so it asks for the rows once.
 * @param {import('react').ReactNode} [props.panel] The open row's panel (`TiendaPanel`), beside the table; none: closed.
 * @param {string|number} [props.filaPanel] The open row's `item_id`, marked as selected.
 * @param {(producto: object) => void} [props.onAbrirFila] A click on a row opens its panel.
 * @param {HTMLElement|null} [props.herramientasEn] Where the page wants the tools (its toolbar, S10): they render
 *   there through a portal; `null` while that place is not mounted yet; left out, they sit right above the table.
 * @param {boolean} [props.telefono] A phone (S13): simple cards (`TiendaTarjetas`) instead of the table; the panel
 *   takes the whole screen (SplitPanelLayout). Presets still set the page's filters; the picker's shown columns
 *   decide which prices a card shows.
 * @param {{columnas: Array<object>, onAlternar: (itemId: number) => void}} [props.equipos] The Notebooks / PCs view
 *   is on: `productos` are its rows (`filasDeEquipos`), `columnas` its spec columns (`GET /catalogo-equipos`).
 *
 * The layout gets no `onClose`: Esc on the panel belongs to Tienda's keyboard hook alone (`useTiendaKeyboard`), which
 * knows the cell editors, the navigation and the page's modals. Two window listeners closing it would make one key's
 * effect depend on which one was registered last.
 */
export default function TiendaTabla({
  productos, loading, ordenColumnas, onOrdenar, ctx, presetParams, aplicarPresetParams, puedeCompartirPresets,
  onColumnasNavegables, onPresetPendiente, panel = null, filaPanel, onAbrirFila, herramientasEn, telefono = false,
  equipos = null,
  markedKey,
}) {
  const layoutStore = useLayoutStore(TIENDA_VISTA);
  const presets = usePresets(TIENDA_VISTA);
  // The remembered preset gives its filters unless the link brought some ("gana el link", like Publicaciones ML).
  const { pending: presetPendiente } = usePresetEntry({
    vista: TIENDA_VISTA,
    store: layoutStore,
    presets,
    hasListParams: Object.keys(presetParams).length > 0,
    applyPresetParams: aplicarPresetParams,
  });
  useEffect(() => {
    onPresetPendiente?.(presetPendiente);
  }, [presetPendiente, onPresetPendiente]);
  const { dense, toggleDense } = useRowDensity(DENSITY_KEY);

  const columns = buildTiendaColumns({ ...ctx, productos, densa: dense });
  // "Predeterminado": today's Normal columns; the instalments are listed but off.
  const columnLayout = layoutView(layoutStore, columns, CUOTAS_OCULTAS);
  const arranged = columnLayout.arrange(columns);
  const shown = equipos ? conEquipos(arranged, equipos) : arranged;

  // The keyboard walks the price columns as shown: the page hears of them whenever the picker changes them.
  const navegables = columnasNavegablesDe(shown);
  const navegablesKey = navegables.join(',');
  useEffect(() => {
    onColumnasNavegables?.(navegablesKey ? navegablesKey.split(',') : []);
  }, [navegablesKey, onColumnasNavegables]);

  const herramientas = (
      <div className={styles.toolbar} role="toolbar" aria-label="Herramientas de la tabla">
        <PresetMenu
          presets={presets}
          view={columnLayout}
          presetParams={presetParams}
          applyPresetParams={aplicarPresetParams}
          normalizeParams={normalizeTiendaPresetParams}
          canShare={puedeCompartirPresets}
          buttonClassName={TOOL_BUTTON}
        />
        <ColumnPicker
          table={columnLayout.pickerTable}
          onReorder={columnLayout.reorder}
          onReset={columnLayout.reset}
          buttonClassName={TOOL_BUTTON}
        />
        <button type="button" className={TOOL_BUTTON} aria-pressed={dense} onClick={toggleDense}>
          <Rows4 size={14} aria-hidden="true" />
          Filas finas
        </button>
      </div>
  );

  return (
    <div className="tienda-tabla-nueva">
      {herramientasEn === undefined ? herramientas : herramientasEn && createPortal(herramientas, herramientasEn)}
      <SplitPanelLayout
        open={Boolean(panel)}
        panel={panel}
        width="lg"
        resizeKey="tienda"
        ariaLabel="Detalle del producto"
      >
        {loading && <div className="loading">Cargando...</div>}
        {!loading && telefono && (
          <TiendaTarjetas
            productos={productos}
            ctx={ctx}
            visibles={new Set(shown.map((c) => c.key))}
            filaPanel={filaPanel}
            onAbrirFila={onAbrirFila}
          />
        )}
        {!loading && !telefono && (
          <TableShell
            columns={shown}
            rows={productos}
            getRowKey={(p) => p.item_id}
            sort={equipos ? undefined : sortDeOrden(ordenColumnas)}
            onSort={equipos ? undefined : onOrdenar}
            getRowDepth={equipos ? profundidadEquipo : undefined}
            getRowTone={tonoDeFila}
            onRowClick={onAbrirFila ? (p, event) => abrirFila(p, event, onAbrirFila) : undefined}
            selectedKey={filaPanel ?? undefined}
            virtualizeFrom={VIRTUALIZE_FROM}
            columnWidths={columnLayout.widths}
            onColumnResize={columnLayout.resize}
            density={dense ? 'dense' : 'normal'}
            ariaLabel="Productos de Tienda"
            emptyMessage="No hay productos para mostrar"
            markedKey={markedKey}
          />
        )}
      </SplitPanelLayout>
    </div>
  );
}
