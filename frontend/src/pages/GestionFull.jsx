import { useEffect, useRef, useState } from 'react';
import { ArrowDown, ArrowUp, Search } from 'lucide-react';
import api from '../services/api';
import { useDebounce } from '../hooks/useDebounce';
import { usePermisos } from '../contexts/PermisosContext';
import { useTiendasOficiales } from '../hooks/useTiendasOficiales';
import { STORE_NONE } from '../constants/tiendasOficiales';
import ModalTesla, { ModalFooterButtons } from '../components/ModalTesla';
import ProductFiltersPanel from '../components/shared/ProductFiltersPanel';
import GestionFullDepositosTab from '../components/gestionFull/GestionFullDepositosTab';
import GestionFullGestorTab from '../components/gestionFull/GestionFullGestorTab';
import GestionFullEnviosTab from '../components/gestionFull/GestionFullEnviosTab';
import PageFilters from '../components/kit/PageFilters';
import PhoneTable from '../components/kit/PhoneTable';
import phone from '../styles/phone.module.css';
import styles from './GestionFull.module.css';

const GROUP_TONES = ['toneA', 'toneB', 'toneC'];
const EMPTY_PRODUCT_FILTERS = { marcas: [], categorias: [], subcategorias: [], pms: [] };
const EMPTY_PRODUCT_OPTIONS = { marcas: [], categorias: [], subcategorias: [], pms: [] };
const TOP_BY_OPTIONS = [
  { value: '', label: 'Sin top' },
  { value: 'ventas_full_7d', label: 'Top 1 Full 7d' },
  { value: 'ventas_full_30d', label: 'Top 1 Full 30d' },
  { value: 'ventas_colecta_flex_7d', label: 'Top 1 C+F 7d' },
  { value: 'ventas_colecta_flex_30d', label: 'Top 1 C+F 30d' },
];
const SORTABLE = [
  { key: 'ean', label: 'EAN' },
  { key: 'descripcion', label: 'Descripción' },
  { key: 'inventory_id', label: 'Código ML' },
  { key: 'user_product_id', label: 'Familia (MLAU)' },
  { key: 'ventas_full_7d', label: 'Full 7d' },
  { key: 'ventas_full_14d', label: 'Full 14d' },
  { key: 'ventas_full_21d', label: 'Full 21d' },
  { key: 'ventas_full_30d', label: 'Full 30d' },
  { key: 'ventas_colecta_flex_7d', label: 'C+F 7d' },
  { key: 'ventas_colecta_flex_30d', label: 'C+F 30d' },
  { key: 'stock_erp', label: 'Stock ERP' },
  { key: 'unidades_por_caja', label: 'U/caja' },
  { key: 'stock_full', label: 'Stock Full' },
  { key: 'target', label: 'Target' },
  { key: null, label: 'Sugerido' },
  { key: 'override', label: 'Override' },
  { key: 'qty_pm', label: 'Qty PM' },
  { key: null, label: 'Listo' },
];

/** Assign a stable tint class per contiguous EAN group. */
function withGroupTones(items) {
  let groupIndex = -1;
  let prevEan = null;
  return items.map((row) => {
    if (row.ean !== prevEan) {
      groupIndex += 1;
      prevEan = row.ean;
    }
    return { ...row, _tone: GROUP_TONES[groupIndex % GROUP_TONES.length] };
  });
}

function cell(value) {
  if (value === null || value === undefined || value === '') return '—';
  return value;
}

function overrideDraftValue(value) {
  if (value === null || value === undefined) return '';
  return String(value);
}

function rowKey(row) {
  return `${row.producto_item_id}-${row.user_product_id || row.inventory_id || ''}`;
}

/** Real Código ML, or synthetic key so override/Listo work before Melí assigns one. */
function overrideKey(row) {
  return row.inventory_id || `NOINV:${row.user_product_id}`;
}

function draftKey(row) {
  return overrideKey(row);
}

export default function GestionFull() {
  const { tienePermiso } = usePermisos();
  const { grupos: tiendaGrupos } = useTiendasOficiales();
  const puedeDepositos = tienePermiso('gestion_full.depositos');
  const puedeGestorPerm = tienePermiso('gestion_full.gestor');
  const [tab, setTab] = useState('plan');
  const [q, setQ] = useState('');
  const [productFilters, setProductFilters] = useState(EMPTY_PRODUCT_FILTERS);
  const [productOptions, setProductOptions] = useState(EMPTY_PRODUCT_OPTIONS);
  const [fullMode, setFullMode] = useState('en');
  const [includeZeroStock, setIncludeZeroStock] = useState(false);
  const [soloListo, setSoloListo] = useState(false);
  const [tiendaCsv, setTiendaCsv] = useState('');
  const [topBy, setTopBy] = useState('');
  const [sort, setSort] = useState('');
  const [sortDir, setSortDir] = useState('asc');
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [puedeGestor, setPuedeGestor] = useState(false);
  const [drafts, setDrafts] = useState({});
  const [savingId, setSavingId] = useState(null);
  const [readyBusyKey, setReadyBusyKey] = useState(null);
  const [listNonce, setListNonce] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [saveError, setSaveError] = useState(null);
  const [resetOpen, setResetOpen] = useState(false);
  const [resetBusy, setResetBusy] = useState(false);
  const [resetMsg, setResetMsg] = useState(null);
  const debouncedQ = useDebounce(q, 300);
  // After Listo/Desbloquear we only need rows; keep panel options and skip the facet DISTINCT.
  const skipFacetsRef = useRef(false);

  useEffect(() => {
    if (tab !== 'plan') return undefined;
    let cancelled = false;
    const load = async () => {
      const wantFacets = !skipFacetsRef.current;
      skipFacetsRef.current = false;
      setLoading(true);
      setLoadError(null);
      setSaveError(null);
      try {
        const { data } = await api.get('/gestion-full', {
          params: {
            q: debouncedQ || undefined,
            marcas: productFilters.marcas.length ? productFilters.marcas.join(',') : undefined,
            categorias: productFilters.categorias.length
              ? productFilters.categorias.join(',')
              : undefined,
            pms: productFilters.pms.length ? productFilters.pms.join(',') : undefined,
            full_mode: fullMode,
            include_zero_stock: includeZeroStock,
            solo_listo: soloListo,
            tiendas: tiendaCsv || undefined,
            sort: sort || undefined,
            sort_dir: sort ? sortDir : undefined,
            top_by: topBy || undefined,
            include_facets: wantFacets,
            limit: 200,
            offset: 0,
          },
        });
        if (cancelled) return;
        const nextItems = withGroupTones(data.items || []);
        setItems(nextItems);
        setTotal(data.total || 0);
        setPuedeGestor(Boolean(data.puede_gestor));
        if (wantFacets) {
          setProductOptions(data.facets?.product || EMPTY_PRODUCT_OPTIONS);
        }
        const nextDrafts = {};
        nextItems.forEach((row) => {
          nextDrafts[draftKey(row)] = overrideDraftValue(row.override);
        });
        setDrafts(nextDrafts);
      } catch {
        if (!cancelled) setLoadError('No se pudo cargar Gestión Full');
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [
    tab,
    debouncedQ,
    productFilters,
    fullMode,
    includeZeroStock,
    soloListo,
    tiendaCsv,
    topBy,
    sort,
    sortDir,
    listNonce,
  ]);

  const clearFilters = () => {
    setQ('');
    setProductFilters(EMPTY_PRODUCT_FILTERS);
    setFullMode('en');
    setIncludeZeroStock(false);
    setSoloListo(false);
    setTiendaCsv('');
    setTopBy('');
    setSort('');
    setSortDir('asc');
  };

  const toggleSort = (key) => {
    if (!key) return;
    if (sort === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
      return;
    }
    setSort(key);
    setSortDir('asc');
  };

  const confirmPlanReset = async () => {
    if (!puedeGestorPerm || resetBusy) return;
    setResetBusy(true);
    setSaveError(null);
    setResetMsg(null);
    try {
      const { data } = await api.post('/gestion-full/plan/reset');
      setResetOpen(false);
      setResetMsg(
        `Reset: ${data.overrides_deleted ?? 0} override(s), ${data.pm_ready_deleted ?? 0} Qty PM`,
      );
      skipFacetsRef.current = true;
      setListNonce((n) => n + 1);
    } catch (err) {
      const status = err?.response?.status;
      setSaveError(
        status === 403
          ? 'No tenés permiso para resetear Planificación'
          : 'No se pudo resetear Planificación',
      );
      setResetOpen(false);
    } finally {
      setResetBusy(false);
    }
  };

  const onDraftChange = (inventoryId, value) => {
    setDrafts((prev) => ({ ...prev, [inventoryId]: value }));
  };

  const saveOverride = async (row) => {
    if (!row.puede_editar_override) return;
    const key = draftKey(row);
    const raw = (drafts[key] ?? '').trim();
    const next =
      raw === '' ? null : Number.parseInt(raw, 10);
    if (raw !== '' && (Number.isNaN(next) || next < 0)) {
      setDrafts((prev) => ({
        ...prev,
        [key]: overrideDraftValue(row.override),
      }));
      return;
    }
    if (next === (row.override ?? null)) return;

    setSavingId(key);
    setSaveError(null);
    try {
      const { data } = await api.patch(`/gestion-full/${encodeURIComponent(overrideKey(row))}`, {
        cantidad: next,
      });
      setItems((prev) =>
        prev.map((item) =>
          rowKey(item) === rowKey(row)
            ? { ...item, override: data.override ?? null }
            : item,
        ),
      );
      setDrafts((prev) => ({
        ...prev,
        [key]: overrideDraftValue(data.override),
      }));
    } catch {
      setSaveError(`No se pudo guardar override de ${row.user_product_id || key}`);
      setDrafts((prev) => ({
        ...prev,
        [key]: overrideDraftValue(row.override),
      }));
    } finally {
      setSavingId(null);
    }
  };

  const markReady = async (row) => {
    if (!row.puede_editar_override || row.pm_ready) return;
    const key = rowKey(row);
    setReadyBusyKey(key);
    setSaveError(null);
    try {
      await api.post('/gestion-full/ready', {
        producto_item_id: row.producto_item_id,
        user_product_id: row.user_product_id,
      });
      skipFacetsRef.current = true;
      setListNonce((n) => n + 1);
    } catch {
      setSaveError(`No se pudo cerrar la línea ${row.user_product_id || row.inventory_id}`);
    } finally {
      setReadyBusyKey(null);
    }
  };

  const unlockReady = async (row) => {
    if (!puedeGestor || !row.pm_ready) return;
    const key = rowKey(row);
    setReadyBusyKey(key);
    setSaveError(null);
    try {
      await api.post('/gestion-full/unlock', {
        producto_item_id: row.producto_item_id,
        user_product_id: row.user_product_id,
      });
      skipFacetsRef.current = true;
      setListNonce((n) => n + 1);
    } catch {
      setSaveError(`No se pudo desbloquear ${row.user_product_id || row.inventory_id}`);
    } finally {
      setReadyBusyKey(null);
    }
  };

  // What the phone's "Filtros" button counts: "En Full" is the page's default, and the search stays in sight.
  const filtrosPuestos =
    Object.values(productFilters).filter((lista) => lista.length > 0).length +
    [fullMode !== 'en', includeZeroStock, soloListo, tiendaCsv, topBy].filter(Boolean).length;

  return (
    <div className={`${styles.page} ${phone.screen}`}>
      <header className={styles.header}>
        <h1 className={styles.title}>Gestión Full</h1>
        <p className={styles.subtitle}>Reposición Full por producto</p>
      </header>

      <div className={`${styles.tabs} ${phone.slide}`} role="tablist" aria-label="Gestión Full">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'plan'}
          className={tab === 'plan' ? styles.tabActive : styles.tab}
          onClick={() => setTab('plan')}
        >
          Planificación
        </button>
        {puedeDepositos && (
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'depositos'}
            className={tab === 'depositos' ? styles.tabActive : styles.tab}
            onClick={() => setTab('depositos')}
          >
            Depósito
          </button>
        )}
        {puedeGestorPerm && (
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'gestor'}
            className={tab === 'gestor' ? styles.tabActive : styles.tab}
            onClick={() => setTab('gestor')}
          >
            Envío
          </button>
        )}
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'envios'}
          className={tab === 'envios' ? styles.tabActive : styles.tab}
          onClick={() => setTab('envios')}
        >
          Consulta envíos
        </button>
      </div>

      {tab === 'depositos' && puedeDepositos ? <GestionFullDepositosTab /> : null}
      {tab === 'gestor' && puedeGestorPerm ? <GestionFullGestorTab /> : null}
      {tab === 'envios' ? <GestionFullEnviosTab puedeGestor={puedeGestorPerm} /> : null}

      {tab === 'plan' && (
      <div className={styles.depositos}>
      <div className={styles.filters}>
        <label className={styles.search}>
          <Search size={14} aria-hidden />
          <input
            className={styles.input}
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="EAN, descripción, inventory_id, MLAU o family_id…"
            aria-label="Buscar"
          />
        </label>
        <PageFilters count={filtrosPuestos} done={loading ? 'Ver filas' : `Ver ${total} ${total === 1 ? 'fila' : 'filas'}`}>
          <ProductFiltersPanel
            value={productFilters}
            onChange={setProductFilters}
            options={productOptions}
            hideSubcategorias
          />
          <label className={styles.filterField}>
            <span className={styles.filterLabel}>Presencia Full</span>
            <select
              className={styles.select}
              value={fullMode}
              onChange={(e) => setFullMode(e.target.value)}
              aria-label="Presencia Full"
            >
              <option value="en">En Full</option>
              <option value="fuera">Fuera de Full</option>
              <option value="todos">Todos</option>
            </select>
          </label>
          <label className={styles.check}>
            <input
              type="checkbox"
              checked={includeZeroStock}
              onChange={(e) => setIncludeZeroStock(e.target.checked)}
            />
            Mostrar sin stock ERP
          </label>
          <label className={styles.check}>
            <input
              type="checkbox"
              checked={soloListo}
              onChange={(e) => setSoloListo(e.target.checked)}
              aria-label="Solo Listo"
            />
            Solo Listo
          </label>
          <label className={styles.filterField}>
            <span className={styles.filterLabel}>Tienda</span>
            <select
              className={styles.select}
              value={tiendaCsv}
              onChange={(e) => setTiendaCsv(e.target.value)}
              aria-label="Tienda"
            >
              <option value="">Todas</option>
              {tiendaGrupos.map((g) => (
                <option key={g.value} value={g.value}>
                  {g.label}
                </option>
              ))}
              <option value={STORE_NONE}>Sin tienda</option>
            </select>
          </label>
          <label className={styles.filterField}>
            <span className={styles.filterLabel}>Top ventas</span>
            <select
              className={styles.select}
              value={topBy}
              onChange={(e) => setTopBy(e.target.value)}
              aria-label="Top ventas"
            >
              {TOP_BY_OPTIONS.map((opt) => (
                <option key={opt.value || 'none'} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <button type="button" className={styles.clearBtn} onClick={clearFilters}>
            Limpiar
          </button>
        </PageFilters>
        {puedeGestorPerm && (
          <button
            type="button"
            className={styles.resetBtn}
            onClick={() => setResetOpen(true)}
            disabled={resetBusy}
          >
            Reset overrides y Qty PM
          </button>
        )}
        <span className={styles.meta}>{total} filas</span>
      </div>

      {loadError && <div className={styles.error}>{loadError}</div>}
      {saveError && <div className={styles.error}>{saveError}</div>}
      {resetMsg && <div className={styles.meta}>{resetMsg}</div>}
      {loading && <div className={styles.loading}>Cargando…</div>}

      {!loading && !loadError && (
        <PhoneTable className={styles.tableWrap} fixed={2} hint>
          <table className={styles.table}>
            <thead>
              <tr>
                {SORTABLE.map((col) => (
                  <th key={col.label}>
                    {col.key ? (
                      <button
                        type="button"
                        className={styles.sortTh}
                        onClick={() => toggleSort(col.key)}
                        aria-label={`Ordenar por ${col.label}`}
                      >
                        {col.label}
                        {sort === col.key &&
                          (sortDir === 'asc' ? (
                            <ArrowUp size={12} aria-hidden />
                          ) : (
                            <ArrowDown size={12} aria-hidden />
                          ))}
                      </button>
                    ) : (
                      col.label
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {items.map((row) => (
                <tr
                  key={rowKey(row)}
                  className={styles[row._tone]}
                >
                  <td className={styles.mono}>{cell(row.ean)}</td>
                  <td className={styles.desc} title={row.descripcion || ''}>
                    {cell(row.descripcion)}
                  </td>
                  <td className={styles.mono}>{cell(row.inventory_id)}</td>
                  <td className={styles.mono}>{cell(row.user_product_id)}</td>
                  <td className={styles.num}>{cell(row.ventas_full_7d)}</td>
                  <td className={styles.num}>{cell(row.ventas_full_14d)}</td>
                  <td className={styles.num}>{cell(row.ventas_full_21d)}</td>
                  <td className={styles.num}>{cell(row.ventas_full_30d)}</td>
                  <td className={styles.num}>{cell(row.ventas_colecta_flex_7d)}</td>
                  <td className={styles.num}>{cell(row.ventas_colecta_flex_30d)}</td>
                  <td className={styles.num}>{cell(row.stock_erp)}</td>
                  <td className={styles.num}>{cell(row.unidades_por_caja)}</td>
                  <td className={styles.num}>{cell(row.stock_full)}</td>
                  <td className={styles.num}>{cell(row.target)}</td>
                  <td className={styles.num}>{cell(row.sugerido)}</td>
                  <td>
                    {row.puede_editar_override ? (
                      <input
                        className={styles.override}
                        type="number"
                        inputMode="numeric"
                        min={0}
                        step={1}
                        value={drafts[draftKey(row)] ?? ''}
                        disabled={savingId === draftKey(row)}
                        onChange={(e) => onDraftChange(draftKey(row), e.target.value)}
                        onBlur={() => saveOverride(row)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.currentTarget.blur();
                          }
                        }}
                        aria-label={`Override ${row.user_product_id || row.inventory_id || ''}`}
                      />
                    ) : (
                      <span className={styles.muted}>{cell(row.override)}</span>
                    )}
                  </td>
                  <td className={styles.num}>{cell(row.qty_pm)}</td>
                  <td className={styles.readyCell}>
                    {row.pm_ready ? (
                      <>
                        <span className={styles.readyBadge} title="Cerrado por el PM">
                          Listo
                        </span>
                        {puedeGestor && (
                          <button
                            type="button"
                            className={styles.unlockBtn}
                            disabled={readyBusyKey === rowKey(row)}
                            onClick={() => unlockReady(row)}
                          >
                            Desbloquear
                          </button>
                        )}
                      </>
                    ) : row.puede_editar_override ? (
                      <button
                        type="button"
                        className={styles.readyBtn}
                        disabled={readyBusyKey === rowKey(row)}
                        onClick={() => markReady(row)}
                      >
                        Cerrar
                      </button>
                    ) : (
                      <span className={styles.muted}>—</span>
                    )}
                  </td>
                </tr>
              ))}
              {items.length === 0 && (
                <tr>
                  <td colSpan={18} className={styles.empty}>
                    Sin filas para estos filtros
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </PhoneTable>
      )}
      </div>
      )}

      <ModalTesla
        isOpen={resetOpen}
        onClose={() => (resetBusy ? null : setResetOpen(false))}
        title="Resetear Planificación"
        subtitle="Borra todos los overrides y Qty PM (Listo), no solo los filtrados. No toca el paquete de envío ni U/caja."
        closeOnOverlay={!resetBusy}
        closeOnEsc={!resetBusy}
        size="sm"
        footer={
          <ModalFooterButtons
            cancelText="Cancelar"
            confirmText="Resetear todo"
            confirmVariant="outline-subtle-danger"
            confirmLoading={resetBusy}
            onCancel={() => setResetOpen(false)}
            onConfirm={confirmPlanReset}
          />
        }
      >
        <p className={styles.meta}>
          Afecta a toda Planificación (ignora filtros activos). Solo el gestor puede hacer
          esto. Los PMs no tienen esta acción. No se puede deshacer.
        </p>
      </ModalTesla>
    </div>
  );
}
