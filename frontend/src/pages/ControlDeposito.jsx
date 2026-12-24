import { useState, useEffect, useCallback, useRef } from 'react';
import { useDebounce } from '../hooks/useDebounce';
import { toLocalDateString } from '../utils/dateUtils';
import { usePermisos } from '../contexts/PermisosContext';
import {
  ScanBarcode, X, ShieldAlert, Ban, Lock,
  Clock, CheckCircle, AlertCircle, Package, RefreshCw, Archive, RotateCcw,
} from 'lucide-react';
import api from '../services/api';
import SearchInput from '../components/SearchInput';
import PhoneTable from '../components/kit/PhoneTable';
import phone from '../styles/phone.module.css';
import styles from './ControlDeposito.module.css';

const ESTADO_CONFIG = {
  pendiente: { label: 'Pendiente', color: 'gray' },
  rma: { label: 'RMA', color: 'blue' },
  deposito: { label: 'Deposito', color: 'green' },
  no_baja: { label: 'No Baja', color: 'orange' },
};

const TERMINAL_STATES = ['deposito', 'no_baja'];

const PAGE_SIZE = 50;

const todayStr = () => toLocalDateString();

// ── Helper: extract challenge word from product description ──

const extractChallengeWord = (text) => {
  if (!text) return null;
  const words = text
    .split(/\s+/)
    .filter((w) => w.length >= 4 && /^[a-záéíóúñü]+$/i.test(w));
  if (words.length === 0) return null;
  return words[Math.floor(Math.random() * words.length)];
};

// The 409 of an EAN shared by several items is a dict without `code`: its message is the root of the body, not `detail`.
const scanErrorMessage = (err) =>
  err.response?.data?.detail || err.response?.data?.message || 'Error procesando escaneo';

const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;

// `omitidos`: someone scanned or marked them meanwhile.
const mensajeViejos = ({ cambiados, omitidos }, viejo) => {
  const yaCambiados = plural(omitidos, 'ya había cambiado', 'ya habían cambiado');
  if (!cambiados) return `Sin cambios: ${yaCambiados}`;
  const hecho = viejo
    ? plural(cambiados, 'item marcado como viejo', 'items marcados como viejos')
    : plural(cambiados, 'item sacado de viejos', 'items sacados de viejos');
  return omitidos ? `${hecho}; ${yaCambiados}` : hecho;
};

// ── Component ───────────────────────────────────────────────

export default function ControlDeposito() {
  const { tienePermiso } = usePermisos();

  // Permission gate
  if (!tienePermiso('rma.control_deposito')) {
    return (
      <div className={styles.noPermiso}>
        <ShieldAlert size={48} />
        <p>No tenés permiso para acceder a esta sección.</p>
      </div>
    );
  }

  return <ControlDepositoInner />;
}

function ControlDepositoInner() {
  const { tienePermiso } = usePermisos();
  const puedeNoBaja = tienePermiso('rma.control_deposito_no_baja');

  // ── Date filters ────────────────────────────────────────────
  const [fechaDesde, setFechaDesde] = useState(todayStr());
  const [fechaHasta, setFechaHasta] = useState(todayStr());
  const [filtroRapidoActivo, setFiltroRapidoActivo] = useState('hoy');

  const aplicarFiltroRapido = (filtro) => {
    const hoy = new Date();
    const fmt = (d) => toLocalDateString(d);
    let desde;
    let hasta = hoy;

    switch (filtro) {
      case 'hoy':
        desde = new Date(hoy);
        break;
      case 'ayer': {
        desde = new Date(hoy);
        desde.setDate(desde.getDate() - 1);
        hasta = new Date(desde);
        break;
      }
      case '3d':
        desde = new Date(hoy);
        desde.setDate(desde.getDate() - 2);
        break;
      case '7d':
        desde = new Date(hoy);
        desde.setDate(desde.getDate() - 6);
        break;
      default:
        return;
    }

    setFiltroRapidoActivo(filtro);
    setFechaDesde(fmt(desde));
    setFechaHasta(fmt(hasta));
  };

  // ── Search / Status filter ──────────────────────────────────
  const [search, setSearch] = useState('');
  const debouncedSearch = useDebounce(search, 400);
  const [filtroEstado, setFiltroEstado] = useState('all');
  const [verViejos, setVerViejos] = useState(false);

  // ── Data ────────────────────────────────────────────────────
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalItems, setTotalItems] = useState(0);

  // ── Stats ───────────────────────────────────────────────────
  const [stats, setStats] = useState({ pendiente: 0, rma: 0, deposito: 0, no_baja: 0, viejos: null });

  // A slower answer to older filters must not replace the current one.
  const pedidoDatos = useRef(0);
  const pedidoStats = useRef(0);

  // ── Selection, to mark or unmark as old ─────────────────────
  const [seleccion, setSeleccion] = useState([]);
  const [marcando, setMarcando] = useState(false);

  // ── Scanner ─────────────────────────────────────────────────
  const [scanInput, setScanInput] = useState('');
  const [scanFeedback, setScanFeedback] = useState(null);
  const scanRef = useRef(null);

  // ── PIN modal ───────────────────────────────────────────────
  const [showPinModal, setShowPinModal] = useState(false);
  const [pinValue, setPinValue] = useState('');
  const [pinLoading, setPinLoading] = useState(false);
  const [pinError, setPinError] = useState(null);
  const [pendingScanPayload, setPendingScanPayload] = useState(null); // `{codigo, item}`, the item the PIN is for
  const pinInputRef = useRef(null);

  // ── Items that share a scanned EAN: `{codigo, items}` ────────
  const [paraElegir, setParaElegir] = useState(null);

  // ── No Baja challenge modal ─────────────────────────────────
  const [showNoBajaModal, setShowNoBajaModal] = useState(false);
  const [noBajaItem, setNoBajaItem] = useState(null);
  const [noBajaChallengeWord, setNoBajaChallengeWord] = useState('');
  const [noBajaChallengeInput, setNoBajaChallengeInput] = useState('');
  const [noBajaMotivo, setNoBajaMotivo] = useState('');
  const [noBajaLoading, setNoBajaLoading] = useState(false);

  // ── Each scan message lasts 3 s of its own ──────────────────
  useEffect(() => {
    if (!scanFeedback) return undefined;
    const timer = setTimeout(() => setScanFeedback(null), 3000);
    return () => clearTimeout(timer);
  }, [scanFeedback]);

  // ── Auto-focus scanner on mount ─────────────────────────────
  useEffect(() => {
    scanRef.current?.focus();
  }, []);

  // ── Build query params ──────────────────────────────────────
  const buildParams = useCallback(() => {
    const p = new URLSearchParams();
    if (fechaDesde) p.append('fecha_desde', fechaDesde);
    if (fechaHasta) p.append('fecha_hasta', fechaHasta);
    if (debouncedSearch) p.append('search', debouncedSearch);
    if (filtroEstado !== 'all') p.append('estado', filtroEstado);
    if (verViejos) p.append('ver_viejos', 'true');
    p.append('page', String(page));
    p.append('page_size', String(PAGE_SIZE));
    return p;
  }, [fechaDesde, fechaHasta, debouncedSearch, filtroEstado, verViejos, page]);

  // ── Load table data ─────────────────────────────────────────
  const cargarDatos = useCallback(async () => {
    const pedido = ++pedidoDatos.current;
    setLoading(true);
    setError(null);
    try {
      const params = buildParams();
      const { data } = await api.get(`/rma-control-deposito/?${params}`);
      if (pedido !== pedidoDatos.current) return;
      const nuevos = data.items || [];
      const paginas = data.total_pages || 1;
      setItems(nuevos);
      setTotalPages(paginas);
      setTotalItems(data.total || 0);
      const pendientes = new Set(nuevos.filter((i) => i.estado === 'pendiente').map((i) => i.id));
      setSeleccion((prev) => prev.filter((id) => pendientes.has(id)));
      // Marking the last page's items can empty it.
      setPage((p) => Math.min(p, paginas));
    } catch (err) {
      if (pedido === pedidoDatos.current) setError(err.response?.data?.detail || 'Error cargando datos');
    } finally {
      if (pedido === pedidoDatos.current) setLoading(false);
    }
  }, [buildParams]);

  // ── Load stats ──────────────────────────────────────────────
  const cargarStats = useCallback(async () => {
    const pedido = ++pedidoStats.current;
    try {
      const p = new URLSearchParams();
      if (fechaDesde) p.append('fecha_desde', fechaDesde);
      if (fechaHasta) p.append('fecha_hasta', fechaHasta);
      if (verViejos) p.append('ver_viejos', 'true');
      const { data } = await api.get(`/rma-control-deposito/stats?${p}`);
      if (pedido !== pedidoStats.current) return;
      setStats({
        pendiente: data.pendiente || 0,
        rma: data.rma || 0,
        deposito: data.deposito || 0,
        no_baja: data.no_baja || 0,
        viejos: data.viejos ?? null,
      });
    } catch {
      // Silencioso — stats no son críticos
    }
  }, [fechaDesde, fechaHasta, verViejos]);

  // ── Effects ─────────────────────────────────────────────────
  useEffect(() => {
    cargarDatos();
  }, [cargarDatos]);

  useEffect(() => {
    cargarStats();
  }, [cargarStats]);

  // After an action: with the filters of now, which may have changed while it was being saved.
  const cargas = useRef(null);
  useEffect(() => {
    cargas.current = { cargarDatos, cargarStats };
  }, [cargarDatos, cargarStats]);
  const recargar = () => {
    cargas.current.cargarDatos();
    cargas.current.cargarStats();
  };

  // Reset page when filters change
  useEffect(() => {
    setPage(1);
  }, [fechaDesde, fechaHasta, debouncedSearch, filtroEstado, verViejos]);

  // ── Scanner ─────────────────────────────────────────────────

  const parseScanInput = (raw) => {
    const trimmed = raw.trim();
    if (trimmed.startsWith('{')) {
      try {
        const parsed = JSON.parse(trimmed);
        return parsed.id || parsed.serial_number || trimmed;
      } catch {
        // Not valid JSON yet, use raw
      }
    }
    return trimmed;
  };

  const executeScan = async (codigo, extra = {}) => {
    const body = { codigo, ...extra };

    const { data } = await api.post('/rma-control-deposito/scan', body);
    return data;
  };

  const handleScan = async () => {
    const raw = scanInput.trim();
    if (!raw) return;

    setScanInput('');
    await escanearCodigo(parseScanInput(raw));
  };

  const escanearCodigo = async (parsed, extra) => {
    setScanFeedback(null);

    try {
      const data = await executeScan(parsed, extra);

      if (data.requires_operador) {
        setPendingScanPayload({ codigo: parsed, item: data.item });
        setPinValue('');
        setPinError(null);
        setShowPinModal(true);
        setTimeout(() => pinInputRef.current?.focus(), 100);
        return;
      }

      setScanFeedback({
        type: 'success',
        message: data.message || 'Escaneado correctamente',
      });

      recargar();
    } catch (err) {
      const respuesta = err.response?.data;
      if (respuesta?.elegir) {
        setParaElegir({ codigo: parsed, items: respuesta.items });
        return;
      }
      setScanFeedback({
        type: 'error',
        message: scanErrorMessage(err),
      });
    }
    scanRef.current?.focus();
  };

  const elegirItem = (id) => {
    const { codigo } = paraElegir;
    setParaElegir(null);
    escanearCodigo(codigo, { item_id: id });
  };

  // The window takes the focus from the scanner box, so a scan cannot go through behind it.
  const elegirRef = useRef(null);
  useEffect(() => {
    if (paraElegir) elegirRef.current?.focus();
  }, [paraElegir]);

  const closeElegir = () => {
    setParaElegir(null);
    scanRef.current?.focus();
  };

  const handleScanKeyDown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleScan();
    }
  };

  // ── PIN modal handlers ──────────────────────────────────────

  const handlePinSubmit = async () => {
    if (pinLoading || pinValue.length !== 4) return;

    setPinLoading(true);
    setPinError(null);

    try {
      const { data: pinData } = await api.post('/config-operaciones/operadores/validar-pin', {
        pin: pinValue,
      });

      if (!pinData.ok) {
        setPinError('PIN inválido');
        setPinLoading(false);
        return;
      }

      // Re-execute scan with operador_id
      setShowPinModal(false);
      setPinValue('');
      setPendingScanPayload(null);

      try {
        const data = await executeScan(pendingScanPayload.codigo, {
          item_id: pendingScanPayload.item.id,
          operador_id: pinData.operador_id,
        });
        setScanFeedback({
          type: 'success',
          message: data.message || 'Escaneado correctamente',
        });

        recargar();
      } catch (err) {
        setScanFeedback({
          type: 'error',
          message: scanErrorMessage(err),
        });
      }
      scanRef.current?.focus();
    } catch (err) {
      setPinError(err.response?.data?.detail || 'Error validando PIN');
    } finally {
      setPinLoading(false);
    }
  };

  const handlePinKeyDown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handlePinSubmit();
    }
  };

  const closePinModal = () => {
    setShowPinModal(false);
    setPinValue('');
    setPinError(null);
    setPendingScanPayload(null);
    scanRef.current?.focus();
  };

  // ── No Baja modal handlers ──────────────────────────────────

  const abrirNoBajaModal = (item) => {
    const word = extractChallengeWord(item.producto_desc);
    setNoBajaItem(item);
    setNoBajaChallengeWord(word || 'CONFIRMAR');
    setNoBajaChallengeInput('');
    setNoBajaMotivo('');
    setShowNoBajaModal(true);
  };

  const handleNoBajaConfirm = async () => {
    if (!noBajaItem) return;
    setNoBajaLoading(true);

    try {
      await api.post(`/rma-control-deposito/${noBajaItem.id}/no-baja`, {
        motivo: noBajaMotivo.trim(),
      });

      setShowNoBajaModal(false);
      setNoBajaItem(null);
      recargar();
    } catch (err) {
      setScanFeedback({
        type: 'error',
        message: err.response?.data?.detail || 'Error al marcar no baja',
      });
    } finally {
      setNoBajaLoading(false);
    }
  };

  const closeNoBajaModal = () => {
    setShowNoBajaModal(false);
    setNoBajaItem(null);
    setNoBajaChallengeInput('');
    setNoBajaMotivo('');
  };

  const noBajaConfirmDisabled =
    noBajaChallengeInput.toLowerCase() !== noBajaChallengeWord.toLowerCase() ||
    noBajaMotivo.trim().length < 3 ||
    noBajaLoading;

  // ── Mark / unmark as old ────────────────────────────────────

  const pendientes = items.filter((i) => i.estado === 'pendiente');
  const elegidos = pendientes.filter((i) => seleccion.includes(i.id));
  const aMarcar = elegidos.filter((i) => !i.viejo).map((i) => i.id);
  const aSacar = elegidos.filter((i) => i.viejo).map((i) => i.id);

  const alternar = (id) =>
    setSeleccion((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const marcarViejos = async (ids, viejo) => {
    setMarcando(true);
    try {
      const { data } = await api.put('/rma-control-deposito/viejos', { ids, viejo });
      setSeleccion((prev) => prev.filter((id) => !ids.includes(id)));
      setScanFeedback({ type: data.cambiados ? 'success' : 'error', message: mensajeViejos(data, viejo) });
      recargar();
    } catch (err) {
      setScanFeedback({ type: 'error', message: err.response?.data?.detail || 'No se pudo guardar el cambio' });
    } finally {
      setMarcando(false);
    }
  };

  // ── Stat click → filter ─────────────────────────────────────

  const handleStatClick = (estado) => {
    setFiltroEstado((prev) => (prev === estado ? 'all' : estado));
  };

  // ── Format date/time ────────────────────────────────────────

  const formatDateTime = (isoStr) => {
    if (!isoStr) return null;
    try {
      const d = new Date(isoStr);
      return d.toLocaleString('es-AR', {
        day: '2-digit',
        month: '2-digit',
        year: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
      });
    } catch {
      return isoStr;
    }
  };

  // ── Render ──────────────────────────────────────────────────

  return (
    <div className={`${styles.container} ${phone.screen}`}>
      {/* ── Scanner Section ──────────────────────────────────── */}
      <div className={styles.scannerSection}>
        <div className={styles.scannerRow}>
          <ScanBarcode size={20} className={styles.scanIcon} />
          <input
            ref={scanRef}
            type="text"
            value={scanInput}
            onChange={(e) => setScanInput(e.target.value)}
            onKeyDown={handleScanKeyDown}
            className={styles.scanInput}
            placeholder="Escanear serie o EAN..."
            autoComplete="off"
            spellCheck={false}
          />
        </div>
        {scanFeedback && (
          <div
            className={
              scanFeedback.type === 'success'
                ? styles.feedbackSuccess
                : styles.feedbackError
            }
          >
            {scanFeedback.type === 'success' ? (
              <CheckCircle size={16} />
            ) : (
              <AlertCircle size={16} />
            )}
            {scanFeedback.message}
          </div>
        )}
      </div>

      {/* ── Stats Bar ────────────────────────────────────────── */}
      <div className={styles.statsBar}>
        {Object.entries(ESTADO_CONFIG).map(([key, cfg]) => (
          <button
            key={key}
            type="button"
            className={`${styles.statCard} ${filtroEstado === key ? styles.statCardActive : ''}`}
            style={{ '--stat-color': `var(--cf-stat-${cfg.color})` }}
            onClick={() => handleStatClick(key)}
          >
            <div className={styles.statAccent} />
            <div className={styles.statValue}>{stats[key] ?? 0}</div>
            <div className={styles.statLabel}>{cfg.label}</div>
          </button>
        ))}
      </div>

      {/* ── Filters Bar ──────────────────────────────────────── */}
      <div className={styles.filtersBar}>
        <div className={styles.filtersLeft}>
          {/* Quick date buttons */}
          <div className={styles.dateQuickFilters}>
            {[
              { key: 'hoy', label: 'Hoy' },
              { key: 'ayer', label: 'Ayer' },
              { key: '3d', label: '3 dias' },
              { key: '7d', label: '7 dias' },
            ].map(({ key, label }) => (
              <button
                key={key}
                type="button"
                className={`${styles.filterBtn} ${filtroRapidoActivo === key ? styles.filterBtnActive : ''}`}
                onClick={() => aplicarFiltroRapido(key)}
              >
                {label}
              </button>
            ))}
          </div>

          {/* Custom date pickers */}
          <input
            type="date"
            value={fechaDesde}
            onChange={(e) => {
              setFechaDesde(e.target.value);
              setFiltroRapidoActivo('custom');
            }}
            className={styles.dateInput}
          />
          <input
            type="date"
            value={fechaHasta}
            onChange={(e) => {
              setFechaHasta(e.target.value);
              setFiltroRapidoActivo('custom');
            }}
            className={styles.dateInput}
          />
        </div>

        <div className={styles.filtersRight}>
          <label className={styles.verViejos} title="Pendientes marcados como viejos, de cualquier fecha">
            <input type="checkbox" checked={verViejos} onChange={(e) => setVerViejos(e.target.checked)} />
            {stats.viejos === null ? 'Ver viejos' : `Ver viejos (${stats.viejos})`}
          </label>
          <SearchInput
            value={search}
            onChange={setSearch}
            placeholder="Buscar serie, EAN, producto..."
            size="sm"
          />

          <button
            type="button"
            className={styles.btnRefresh}
            onClick={recargar}
            aria-label="Recargar datos"
          >
            <RefreshCw size={16} />
          </button>
        </div>
      </div>

      {/* ── Status Tabs ──────────────────────────────────────── */}
      <div className={`${styles.statusTabs} ${phone.slide}`}>
        <button
          type="button"
          className={`${styles.statusTab} ${filtroEstado === 'all' ? styles.statusTabActive : ''}`}
          onClick={() => setFiltroEstado('all')}
        >
          Todos
          <span className={styles.tabCount}>{stats.pendiente + stats.rma + stats.deposito + stats.no_baja}</span>
        </button>
        {Object.entries(ESTADO_CONFIG).map(([key, cfg]) => (
          <button
            key={key}
            type="button"
            className={`${styles.statusTab} ${filtroEstado === key ? styles.statusTabActive : ''}`}
            onClick={() => setFiltroEstado(key)}
          >
            {cfg.label}
            <span className={styles.tabCount}>{stats[key] ?? 0}</span>
          </button>
        ))}
      </div>

      {/* ── Table ────────────────────────────────────────────── */}
      {loading ? (
        <div className={styles.loading}>Cargando...</div>
      ) : error ? (
        <div className={styles.error}>{error}</div>
      ) : items.length === 0 ? (
        <div className={styles.empty}>
          <Package size={32} />
          <p>No se encontraron items para los filtros seleccionados.</p>
        </div>
      ) : (
        <>
          {elegidos.length > 0 && (
            <div className={styles.seleccionBar}>
              <span>{plural(elegidos.length, 'seleccionado', 'seleccionados')}</span>
              {aMarcar.length > 0 && (
                <button
                  type="button"
                  className="btn-tesla outline sm"
                  disabled={marcando}
                  onClick={() => marcarViejos(aMarcar, true)}
                >
                  <Archive size={14} />
                  Marcar como viejos ({aMarcar.length})
                </button>
              )}
              {aSacar.length > 0 && (
                <button
                  type="button"
                  className="btn-tesla outline sm"
                  disabled={marcando}
                  onClick={() => marcarViejos(aSacar, false)}
                >
                  <RotateCcw size={14} />
                  Sacar de viejos ({aSacar.length})
                </button>
              )}
            </div>
          )}
          <PhoneTable className={styles.tableContainer} fixed={2} hint>
            <table className="table-tesla striped">
              <thead>
                <tr className="table-tesla-head">
                  <th className={styles.cellCheck}>
                    {pendientes.length > 0 && (
                      <input
                        type="checkbox"
                        aria-label="Seleccionar todos los pendientes"
                        checked={elegidos.length === pendientes.length}
                        onChange={(e) => setSeleccion(e.target.checked ? pendientes.map((i) => i.id) : [])}
                      />
                    )}
                  </th>
                  <th>Serie</th>
                  <th>EAN</th>
                  <th>Producto</th>
                  <th>Caso</th>
                  <th>Estado</th>
                  <th>Escaneado RMA</th>
                  <th>Escaneado Depo</th>
                  <th>Acciones</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id}>
                    <td className={styles.cellCheck}>
                      {item.estado === 'pendiente' && (
                        <input
                          type="checkbox"
                          aria-label={`Seleccionar ${item.serial_number || item.numero_caso}`}
                          checked={seleccion.includes(item.id)}
                          onChange={() => alternar(item.id)}
                        />
                      )}
                    </td>
                    <td className={styles.cellMono}>{item.serial_number || '—'}</td>
                    <td className={styles.cellMono}>{item.ean || '—'}</td>
                    <td className={styles.cellProducto} title={item.producto_desc}>
                      {item.producto_desc || '—'}
                    </td>
                    <td>{item.numero_caso || '—'}</td>
                    <td className={styles.cellEstado}>
                      <span
                        className={styles.badge}
                        style={{
                          '--badge-color': `var(--cf-badge-${ESTADO_CONFIG[item.estado]?.color || 'gray'})`,
                        }}
                      >
                        {ESTADO_CONFIG[item.estado]?.label || item.estado}
                      </span>
                      {item.viejo && (
                        <>
                          <span className={styles.readSpace}> </span>
                          <span className={styles.tagViejo}>Viejo</span>
                        </>
                      )}
                    </td>
                    <td className={styles.cellDate}>
                      {item.pistoleado_rma_fecha ? (
                        <span className={styles.dateScanned}>
                          <Clock size={13} />
                          {formatDateTime(item.pistoleado_rma_fecha)}
                        </span>
                      ) : (
                        <span className={styles.cellMuted}>—</span>
                      )}
                    </td>
                    <td className={styles.cellDate}>
                      {item.pistoleado_depo_fecha ? (
                        <span className={styles.dateScanned}>
                          <Clock size={13} />
                          {formatDateTime(item.pistoleado_depo_fecha)}
                        </span>
                      ) : (
                        <span className={styles.cellMuted}>—</span>
                      )}
                    </td>
                    <td>
                      {puedeNoBaja && !TERMINAL_STATES.includes(item.estado) && (
                        <button
                          type="button"
                          className={styles.actionBtn}
                          onClick={() => abrirNoBajaModal(item)}
                          title="Marcar como No Baja"
                        >
                          <Ban size={14} />
                          No baja
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </PhoneTable>

          {/* ── Pagination ───────────────────────────────────── */}
          <div className={styles.pagination}>
            <span className={styles.paginationInfo}>
              {totalItems} item{totalItems !== 1 ? 's' : ''} — Pag. {page} de {totalPages}
            </span>
            <div className={styles.paginationControls}>
              <button
                type="button"
                className={styles.paginationBtn}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page <= 1}
              >
                Anterior
              </button>
              <button
                type="button"
                className={styles.paginationBtn}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page >= totalPages}
              >
                Siguiente
              </button>
            </div>
          </div>
        </>
      )}

      {/* ── PIN Modal ────────────────────────────────────────── */}
      {showPinModal && (
        <div className={`${styles.sheetOverlay} ${phone.overlay}`}>
          <div className={`${styles.pinModal} ${phone.modal}`}>
            <div className={styles.modalHeader}>
              <h3>
                <Lock size={18} />
                Operador requerido
              </h3>
              <button
                type="button"
                className={styles.modalClose}
                onClick={closePinModal}
                aria-label="Cerrar modal"
              >
                <X size={20} />
              </button>
            </div>

            <div className={`${styles.modalBody} ${phone.modalBody}`}>
              <p className={styles.pinInstructions}>
                Ingresá tu PIN de 4 digitos para continuar.
              </p>
              {pendingScanPayload?.item && (
                <p className={styles.pinItem}>
                  {pendingScanPayload.item.serial_number || 'Sin serie'} · {pendingScanPayload.item.numero_caso}
                </p>
              )}
              <input
                ref={pinInputRef}
                type="password"
                maxLength={4}
                value={pinValue}
                onChange={(e) => {
                  const val = e.target.value.replace(/\D/g, '');
                  setPinValue(val);
                }}
                onKeyDown={handlePinKeyDown}
                className={styles.pinInput}
                placeholder="••••"
                autoComplete="off"
                inputMode="numeric"
              />
              {pinError && (
                <div className={styles.pinError}>
                  <AlertCircle size={14} />
                  {pinError}
                </div>
              )}
            </div>

            <div className={styles.modalFooter}>
              <button
                type="button"
                className={styles.btnCancelar}
                onClick={closePinModal}
              >
                Cancelar
              </button>
              <button
                type="button"
                className={styles.btnConfirm}
                onClick={handlePinSubmit}
                disabled={pinValue.length !== 4 || pinLoading}
              >
                {pinLoading ? 'Validando...' : 'Confirmar'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── Choose among the items of an EAN ─────────────────── */}
      {paraElegir && (
        <div className={`${styles.sheetOverlay} ${phone.overlay}`}>
          <div
            className={`${styles.elegirModal} ${phone.modal}`}
            role="dialog"
            aria-modal="true"
            aria-labelledby="elegir-titulo"
            tabIndex={-1}
            ref={elegirRef}
            onKeyDown={(e) => e.key === 'Escape' && closeElegir()}
          >
            <div className={styles.modalHeader}>
              <h3 id="elegir-titulo">¿Cuál es?</h3>
            </div>
            <div className={`${styles.modalBody} ${phone.modalBody}`}>
              <p className={styles.pinInstructions}>
                Hay {paraElegir.items.length} items con el EAN {paraElegir.codigo}. Elegí el que tenés en la mano.
              </p>
              <div className={styles.elegirLista}>
                {paraElegir.items.map((v) => (
                  <button key={v.id} type="button" className={styles.elegirItem} onClick={() => elegirItem(v.id)}>
                    <span className={styles.elegirTitulo}>
                      <strong>{v.serial_number || 'Sin serie'}</strong>
                      <span
                        className={styles.badge}
                        style={{ '--badge-color': `var(--cf-badge-${ESTADO_CONFIG[v.estado]?.color || 'gray'})` }}
                      >
                        {v.estado === 'rma' ? 'En RMA' : ESTADO_CONFIG[v.estado]?.label || v.estado}
                      </span>
                    </span>
                    <span>
                      {v.numero_caso} · enviado el {formatDateTime(v.created_at) || '—'}
                    </span>
                    <span>{v.producto_desc || '—'}</span>
                  </button>
                ))}
              </div>
            </div>
            <div className={styles.modalFooter}>
              <button type="button" className={styles.btnCancelar} onClick={closeElegir}>
                Cancelar
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── No Baja Challenge Modal ──────────────────────────── */}
      {showNoBajaModal && noBajaItem && (
        <div className={`${styles.sheetOverlay} ${phone.overlay}`}>
          <div className={`${styles.challengeModal} ${phone.modal}`}>
            <div className={styles.modalHeader}>
              <h3>
                <Ban size={18} />
                Marcar como No Baja
              </h3>
              <button
                type="button"
                className={styles.modalClose}
                onClick={closeNoBajaModal}
                aria-label="Cerrar modal"
              >
                <X size={20} />
              </button>
            </div>

            <div className={`${styles.modalBody} ${phone.modalBody}`}>
              <div className={styles.challengeItemInfo}>
                <p><strong>Serie:</strong> {noBajaItem.serial_number || '—'}</p>
                <p><strong>Producto:</strong> {noBajaItem.producto_desc || '—'}</p>
              </div>

              <div className={styles.challengeSection}>
                <p className={styles.challengeLabel}>
                  Escribi <strong>{noBajaChallengeWord}</strong> para confirmar:
                </p>
                <input
                  type="text"
                  value={noBajaChallengeInput}
                  onChange={(e) => setNoBajaChallengeInput(e.target.value)}
                  className={styles.challengeInput}
                  placeholder={noBajaChallengeWord}
                  autoFocus
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>

              <div className={styles.challengeSection}>
                <p className={styles.challengeLabel}>
                  Motivo <span className={styles.required}>(obligatorio, min. 3 caracteres)</span>:
                </p>
                <textarea
                  value={noBajaMotivo}
                  onChange={(e) => setNoBajaMotivo(e.target.value)}
                  className={styles.challengeTextarea}
                  placeholder="Describí el motivo por el que no baja..."
                  rows={3}
                />
              </div>
            </div>

            <div className={styles.modalFooter}>
              <button
                type="button"
                className={styles.btnCancelar}
                onClick={closeNoBajaModal}
              >
                Cancelar
              </button>
              <button
                type="button"
                className={styles.btnConfirmDanger}
                onClick={handleNoBajaConfirm}
                disabled={noBajaConfirmDisabled}
              >
                {noBajaLoading ? 'Procesando...' : 'Confirmar No Baja'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
