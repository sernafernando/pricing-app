import { useState, useEffect, useCallback, useRef } from 'react';
import {
  ScanBarcode, CheckCircle, AlertCircle, XCircle, Box, BarChart3,
  Volume2, VolumeX, Undo2, Clock,
} from 'lucide-react';
import api from '../services/api';
import { toLocalDateString } from '../utils/dateUtils';
import { useAsignarIgual } from '../hooks/useAsignarIgual';
import styles from './TabPistoleado.module.css';

// ── Comandos QR (texto plano escaneado) ─────────────────────────────

// Patrones de contenedores — dinámicos, cualquier número es válido
const CONTENEDOR_REGEX = /^(CAJA|SUELTOS)\s+\d+$/;
const CONTENEDORES_FIJOS = ['EXTRA', 'POR FUERA'];

const esContenedor = (upper) =>
  CONTENEDOR_REGEX.test(upper) || CONTENEDORES_FIJOS.includes(upper);

const COMANDO_ANULAR = 'ANULAR';
const COMANDO_CONTADOR = 'BACKUP';

const MAX_LOG_ITEMS = 50;

// ── Buffer de etiquetas sin logística (para doble escaneo) ──────────
const SIN_LOGISTICA_MAX = 5;
const SIN_LOGISTICA_TTL_MS = 60_000; // 1 minuto

// ── TTS helper ──────────────────────────────────────────────────────

// ── Audio local (archivos MP3 pregenerados) ─────────────────────────

const SOUND_BASE = '/sounds';

// Cache de Audio objects para evitar recargar
const audioCache = new Map();

const getAudio = (filename) => {
  if (audioCache.has(filename)) return audioCache.get(filename);
  const audio = new Audio(`${SOUND_BASE}/${filename}.mp3`);
  audioCache.set(filename, audio);
  return audio;
};

const playSound = (filename) => {
  const audio = getAudio(filename);
  audio.currentTime = 0;
  audio.play().catch(() => {}); // Silenciar error si no hay interacción
};

// Reproducir varios audios en secuencia (ej: "86", "de", "222")
const playSoundSequence = (filenames) => {
  if (!filenames.length) return;
  let i = 0;
  const playNext = () => {
    if (i >= filenames.length) return;
    const audio = getAudio(filenames[i]);
    audio.currentTime = 0;
    audio.onended = () => {
      i++;
      playNext();
    };
    audio.play().catch(() => {});
  };
  playNext();
};

// Convertir nombre de contenedor a archivo de audio
// "CAJA 1" → "caja_1", "SUELTOS 2" → "sueltos_2", "POR FUERA" → "por_fuera"
const contenedorToSound = (nombre) =>
  nombre.toLowerCase().replace(/\s+/g, '_');

// ── QR parser ───────────────────────────────────────────────────────

const parseQrInput = (raw, logisticasList = []) => {
  const trimmed = raw.trim();
  if (!trimmed) return null;

  // Comando de contenedor (CAJA N, SUELTOS N, EXTRA, POR FUERA)
  const upper = trimmed.toUpperCase();
  if (esContenedor(upper)) {
    return { type: 'contenedor', value: upper };
  }
  if (upper === COMANDO_ANULAR) {
    return { type: 'anular' };
  }
  if (upper === COMANDO_CONTADOR) {
    return { type: 'contador' };
  }

  // Nombre de logística (case-insensitive)
  const lower = trimmed.toLowerCase();
  const matchedLogistica = logisticasList.find(
    (l) => l.nombre.toLowerCase() === lower,
  );
  if (matchedLogistica) {
    return { type: 'logistica', logistica: matchedLogistica };
  }

  // JSON de etiqueta de envío
  try {
    const data = JSON.parse(trimmed);
    const shippingId = data.id || data.shipping_id;
    if (shippingId) {
      return { type: 'etiqueta', shippingId: String(shippingId) };
    }
  } catch {
    // No es JSON, podría ser un shipping_id directo (numérico o manual MAN_*)
    if (/^\d{8,}$/.test(trimmed) || /^MAN_/i.test(trimmed)) {
      return { type: 'etiqueta', shippingId: trimmed };
    }
  }

  return { type: 'desconocido', raw: trimmed };
};

// ── sessionStorage helpers ───────────────────────────────────────────

const SS_PREFIX = 'pistoleado_';

const ssGet = (key, fallback) => {
  try {
    const raw = sessionStorage.getItem(`${SS_PREFIX}${key}`);
    return raw !== null ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
};

const ssSet = (key, value) => {
  try {
    sessionStorage.setItem(`${SS_PREFIX}${key}`, JSON.stringify(value));
  } catch {
    // sessionStorage lleno o deshabilitado — ignorar
  }
};

// ────────────────────────────────────────────────────────────────────

export default function TabPistoleado({ operador = null }) {
  // Logística y caja activas (persistidos en sessionStorage)
  const [logisticas, setLogisticas] = useState([]);
  const [logisticaId, setLogisticaId] = useState(() => ssGet('logisticaId', ''));
  const [cajaActiva, setCajaActiva] = useState(() => ssGet('cajaActiva', ''));

  // Scan
  const [scanInput, setScanInput] = useState('');
  const [scanLog, setScanLog] = useState(() => {
    const saved = ssGet('scanLog', []);
    // Restaurar Date objects de los timestamps
    return saved.map((item) => ({ ...item, time: new Date(item.time) }));
  });
  const [processing, setProcessing] = useState(false);
  const scanRef = useRef(null);
  const { conPregunta, pregunta: preguntaFueraDeZona } = useAsignarIgual({ cancelar: 'No asignar' });

  // Buffer de etiquetas sin logística (doble escaneo para asignar)
  const sinLogisticaBuffer = useRef([]);

  // Stats
  const [stats, setStats] = useState(null);

  // Audio
  const [ttsEnabled, setTtsEnabled] = useState(() => ssGet('ttsEnabled', true));

  // ── Persistir estado en sessionStorage ───────────────────────

  useEffect(() => { ssSet('logisticaId', logisticaId); }, [logisticaId]);
  useEffect(() => { ssSet('cajaActiva', cajaActiva); }, [cajaActiva]);
  useEffect(() => { ssSet('scanLog', scanLog); }, [scanLog]);
  useEffect(() => { ssSet('ttsEnabled', ttsEnabled); }, [ttsEnabled]);

  // ── Cargar logísticas ───────────────────────────────────────

  const cargarLogisticas = useCallback(async () => {
    try {
      // Cargar logísticas activas (incluye pistoleado_asigna)
      const { data } = await api.get('/logisticas');
      setLogisticas(data);
    } catch (err) {
      console.error('Error cargando logísticas:', err);
    }
  }, []);

  useEffect(() => {
    cargarLogisticas();
  }, [cargarLogisticas]);

  // ── Cargar stats ────────────────────────────────────────────

  const cargarStats = useCallback(async () => {
    if (!logisticaId) {
      setStats(null);
      return;
    }
    try {
      const { data } = await api.get('/etiquetas-envio/pistoleado/stats', {
        params: {
          fecha: toLocalDateString(),
          logistica_id: logisticaId,
        },
      });
      setStats(data);

      // Check 100% completion (skip for "asigna" logistics — their total is a moving target)
      const logActiva = logisticas.find((l) => l.id === Number(logisticaId));
      if (data.total_etiquetas > 0 && data.pistoleadas === data.total_etiquetas && !logActiva?.pistoleado_asigna) {
        const logNombre = logActiva?.nombre || '';
        const prepMsg = data.en_preparacion > 0
          ? ` — ${data.en_preparacion} en preparación`
          : '';
        addLog('complete', `${logNombre} completa: ${data.pistoleadas}/${data.total_etiquetas}${prepMsg}`);
        if (ttsEnabled) {
          // Secuencia: "logística completa" + (si hay en prep) "N en preparación"
          const seq = ['logistica_completa'];
          if (data.en_preparacion > 0 && data.en_preparacion <= 500) {
            seq.push(String(data.en_preparacion), 'en_preparacion');
          }
          playSoundSequence(seq);
        }
      }
    } catch (err) {
      console.error('Error cargando stats:', err);
    }
  }, [logisticaId, logisticas, ttsEnabled]);

  useEffect(() => {
    cargarStats();
  }, [cargarStats]);

  // ── Auto-focus ──────────────────────────────────────────────

  useEffect(() => {
    scanRef.current?.focus();
  }, [cajaActiva, logisticaId]);

  // Re-enfocar input cuando termina de procesar (el DOM ya quitó disabled)
  useEffect(() => {
    if (!processing) {
      scanRef.current?.focus();
    }
  }, [processing]);

  // ── Log de escaneos ─────────────────────────────────────────

  const addLog = (type, message, extra = {}) => {
    setScanLog((prev) => [
      { id: Date.now(), type, message, time: new Date(), ...extra },
      ...prev.slice(0, MAX_LOG_ITEMS - 1),
    ]);
  };

  // ── Handlers de comandos ────────────────────────────────────

  const handleComando = async (parsed) => {
    switch (parsed.type) {
      case 'contenedor': {
        setCajaActiva(parsed.value);
        addLog('comando', `Modo: ${parsed.value}`);
        if (ttsEnabled) {
          const soundFile = contenedorToSound(parsed.value);
          // Intentar reproducir audio específico, fallback a scan_ok
          const audio = new Audio(`${SOUND_BASE}/${soundFile}.mp3`);
          audio.onerror = () => playSound('scan_ok');
          audio.play().catch(() => playSound('scan_ok'));
        }
        break;
      }
      case 'logistica': {
        setLogisticaId(String(parsed.logistica.id));
        addLog('comando', `Logística: ${parsed.logistica.nombre}`);
        if (ttsEnabled) {
          // Intentar audio específico (logistica_{id}.mp3), fallback a scan_ok
          const soundFile = `logistica_${parsed.logistica.id}`;
          const audio = new Audio(`${SOUND_BASE}/${soundFile}.mp3`);
          audio.onerror = () => playSound('scan_ok');
          audio.play().catch(() => playSound('scan_ok'));
        }
        break;
      }
      case 'anular': {
        await handleAnular();
        break;
      }
      case 'contador': {
        const pistoleadas = stats?.pistoleadas || 0;
        const total = stats?.total_etiquetas || 0;
        if (ttsEnabled && pistoleadas > 0 && pistoleadas <= 500) {
          const sequence = [String(pistoleadas)];
          if (total > 0 && total <= 500) {
            sequence.push('de', String(total));
          }
          playSoundSequence(sequence);
        }
        addLog('comando', `Contador: ${pistoleadas}/${total}`);
        break;
      }
      case 'desconocido': {
        addLog('error', `QR no reconocido: ${parsed.raw}`);
        break;
      }
      default:
        break;
    }
  };

  const handleAnular = async () => {
    // Buscar el último pistoleado exitoso en el log
    const ultimoExito = scanLog.find((item) => item.type === 'success');
    if (!ultimoExito?.shippingId) {
      addLog('error', 'No hay pistoleado reciente para anular');
      return;
    }

    try {
      const { data } = await api.delete(
        `/etiquetas-envio/pistolear/${ultimoExito.shippingId}`,
        { params: { operador_id: operador?.operadorActivo?.id } },
      );
      addLog('anulado', `Anulado: ${ultimoExito.shippingId} por ${data.anulado_por}`);
      if (ttsEnabled) playSound('invalid_scan');
      cargarStats();
    } catch (err) {
      const detail = err.response?.data?.detail || 'Error al anular';
      addLog('error', `Error anulando: ${detail}`);
    }
  };

  // ── Handler principal de scan ───────────────────────────────

  const handleScan = async () => {
    const raw = scanInput.trim();
    if (!raw || processing) return;

    setScanInput('');
    const parsed = parseQrInput(raw, logisticas);

    if (!parsed) return;

    // Si no es etiqueta, es un comando
    if (parsed.type !== 'etiqueta') {
      await handleComando(parsed);
      scanRef.current?.focus();
      return;
    }

    // Validar requisitos
    if (!logisticaId) {
      addLog('error', 'Seleccioná una logística antes de pistolear');
      scanRef.current?.focus();
      return;
    }
    if (!cajaActiva) {
      addLog('error', 'Escaneá un QR de caja primero (ej: CAJA 1)');
      scanRef.current?.focus();
      return;
    }
    if (!operador?.operadorActivo?.id) {
      addLog('error', 'Operador no identificado');
      scanRef.current?.focus();
      return;
    }

    // Chequear si esta etiqueta está en el buffer de "sin logística" (doble escaneo)
    const ahora = Date.now();
    sinLogisticaBuffer.current = sinLogisticaBuffer.current.filter(
      (e) => ahora - e.time < SIN_LOGISTICA_TTL_MS,
    );
    const enBuffer = sinLogisticaBuffer.current.some(
      (e) => e.shippingId === parsed.shippingId,
    );

    // Pistolear
    setProcessing(true);
    try {
      let preguntado = null;
      const respuesta = await conPregunta(
        (extra) =>
          api.post('/etiquetas-envio/pistolear', {
            shipping_id: parsed.shippingId,
            caja: cajaActiva,
            logistica_id: Number(logisticaId),
            operador_id: operador.operadorActivo.id,
            ...(enBuffer && { forzar_asignacion: true }),
            ...extra,
          }),
        {
          envio: parsed.shippingId,
          onPregunta: (info) => {
            preguntado = info;
            if (ttsEnabled) playSound('invalid_scan');
          },
        },
      );
      if (!respuesta) {
        addLog('error', `${parsed.shippingId}: no se asignó ni se pistoleó. ${preguntado.message}`, {
          shippingId: parsed.shippingId,
        });
        return;
      }
      const { data } = respuesta;

      // Limpiar del buffer si se asignó por doble escaneo
      if (enBuffer) {
        sinLogisticaBuffer.current = sinLogisticaBuffer.current.filter(
          (e) => e.shippingId !== parsed.shippingId,
        );
      }

      const estadoErpMsg = data.estado_erp === 'En Preparación' ? ' — Pedido en preparación' : '';
      const asignadaMsg = data.logistica_asignada ? ' [ASIGNADA]' : '';
      addLog('success', `${parsed.shippingId}${asignadaMsg}${estadoErpMsg} — ${data.receiver_name || 'Sin nombre'} — ${data.cordon || data.ciudad || ''} — ${cajaActiva}`, {
        shippingId: parsed.shippingId,
      });

      // Sonar el total de pistoleadas en la logística
      const newTotal = (stats?.pistoleadas || 0) + 1;
      const enPreparacion = data.estado_erp === 'En Preparación';
      if (ttsEnabled) {
        if (newTotal > 0 && newTotal <= 500) {
          if (enPreparacion) {
            playSoundSequence([String(newTotal), 'preparation']);
          } else {
            playSound(String(newTotal));
          }
        } else {
          playSound('scan_ok');
        }
      }
      cargarStats();
    } catch (err) {
      const status = err.response?.status;
      // El exception handler normaliza a { error: { code, message, ...extras } }
      // Fallback a .detail para compatibilidad con responses no normalizados
      const errBody = err.response?.data?.error || err.response?.data?.detail;
      const info = typeof errBody === 'object' ? errBody : {};

      if (info.code === 'VENTA_ANULADA') {
        addLog('error', info.message, { shippingId: parsed.shippingId });
        if (ttsEnabled) playSound('invalid_scan');
      } else if (status === 409) {
        // Ya pistoleada
        addLog('duplicate', `Ya pistoleada: ${parsed.shippingId} por ${info.pistoleado_por || '?'} en ${info.pistoleado_caja || '?'}`, {
          shippingId: parsed.shippingId,
        });
        if (ttsEnabled) playSound('scan_duplicate');
      } else if (status === 422) {
        // Logística no coincide o sin asignar
        const sinAsignar = info.code === 'SIN_LOGISTICA' || info.etiqueta_logistica_id === null;

        if (sinAsignar) {
          // Agregar al buffer para doble escaneo (máx 5 entradas, 1 min TTL)
          const yaEnBuffer = sinLogisticaBuffer.current.some(
            (e) => e.shippingId === parsed.shippingId,
          );
          if (!yaEnBuffer) {
            sinLogisticaBuffer.current = [
              ...sinLogisticaBuffer.current.slice(-(SIN_LOGISTICA_MAX - 1)),
              { shippingId: parsed.shippingId, time: Date.now() },
            ];
          }
          addLog('logistica_error', `Sin logística: ${parsed.shippingId} — escaneá de nuevo para asignar ${info.pistoleando_logistica || '?'}`, {
            shippingId: parsed.shippingId,
          });
        } else {
          addLog('logistica_error', `Logística no coincide: ${parsed.shippingId} — asignada a ${info.etiqueta_logistica || '?'}, pistoleando ${info.pistoleando_logistica || '?'}`, {
            shippingId: parsed.shippingId,
          });
        }
        if (ttsEnabled) playSound(sinAsignar ? 'sin_logistica' : 'invalid_scan');
      } else if (status === 404) {
        addLog('error', `No encontrada: ${parsed.shippingId}`);
        if (ttsEnabled) playSound('invalid_scan');
      } else {
        const msg = info.message || (typeof errBody === 'string' ? errBody : 'Error desconocido');
        addLog('error', `Error: ${msg}`);
        if (ttsEnabled) playSound('upload_error');
      }
    } finally {
      setProcessing(false);
      scanRef.current?.focus();
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleScan();
    }
  };

  // ── Render ──────────────────────────────────────────────────

  const logisticaActiva = logisticas.find((l) => String(l.id) === logisticaId);
  const modoAsignacion = logisticaActiva?.pistoleado_asigna || false;
  const porcentaje = stats ? stats.porcentaje : 0;

  return (
    <div className={styles.container}>
      {preguntaFueraDeZona}

      {/* Controles superiores */}
      <div className={styles.controlsBar}>
        <div className={styles.controlGroup}>
          <label className={styles.controlLabel}>Logística</label>
          <select
            value={logisticaId}
            onChange={(e) => setLogisticaId(e.target.value)}
            className={styles.selectLogistica}
          >
            <option value="">Seleccionar logística...</option>
            {logisticas.map((l) => (
              <option key={l.id} value={l.id}>{l.nombre}</option>
            ))}
          </select>
          {modoAsignacion && (
            <div className={styles.modoAsignacionBadge} title="Al pistolear, asigna esta logística automáticamente">
              <ScanBarcode size={14} />
              Modo asignación
            </div>
          )}
        </div>

        <div className={styles.controlGroup}>
          <label className={styles.controlLabel}>Caja activa</label>
          <div
            className={`${styles.cajaIndicator} ${cajaActiva ? styles.cajaActiva : styles.cajaPendiente}`}
          >
            <Box size={16} />
            {cajaActiva || 'Sin caja — escaneá un QR de caja'}
          </div>
        </div>

        <button
          className={`${styles.ttsToggle} ${ttsEnabled ? styles.ttsOn : styles.ttsOff}`}
          onClick={() => setTtsEnabled((prev) => !prev)}
          aria-label={ttsEnabled ? 'Desactivar audio' : 'Activar audio'}
          title={ttsEnabled ? 'Audio activado' : 'Audio desactivado'}
        >
          {ttsEnabled ? <Volume2 size={18} /> : <VolumeX size={18} />}
        </button>
      </div>

      {/* Scanner */}
      <div className={styles.scannerSection}>
        <ScanBarcode size={20} style={{ color: 'var(--text-tertiary)', flexShrink: 0 }} />
        <input
          ref={scanRef}
          type="text"
          value={scanInput}
          onChange={(e) => setScanInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={
            !logisticaId
              ? 'Seleccioná una logística primero...'
              : !cajaActiva
              ? 'Escaneá un QR de caja para empezar...'
              : 'Escanear QR de etiqueta...'
          }
          className={styles.scannerInput}
          autoComplete="off"
          disabled={processing}
          autoFocus
        />
        {processing && <div className={styles.processingIndicator}>Procesando...</div>}
      </div>

      {/* Stats */}
      {stats && logisticaId && (
        <div className={styles.statsSection}>
          <div className={styles.statsGrid}>
            <div className={styles.statCard}>
              <div className={`${styles.statValue} ${styles.statPrimary}`}>
                {stats.pistoleadas}/{stats.total_etiquetas}
              </div>
              <div className={styles.statLabel}>Pistoleadas</div>
            </div>
            <div className={styles.statCard}>
              <div className={styles.statValue}>{stats.pendientes}</div>
              <div className={styles.statLabel}>Pendientes</div>
            </div>
            {stats.en_preparacion > 0 && (
              <div className={`${styles.statCard} ${styles.statCardWarning}`}>
                <div className={`${styles.statValue} ${styles.statWarning}`}>
                  <Clock size={18} style={{ display: 'inline', verticalAlign: 'middle', marginRight: 4 }} />
                  {stats.en_preparacion}
                </div>
                <div className={styles.statLabel}>En Preparación</div>
              </div>
            )}
          </div>

          {/* Progress bar */}
          <div className={styles.progressContainer}>
            <div className={styles.progressBar}>
              <div
                className={`${styles.progressFill} ${porcentaje === 100 ? styles.progressComplete : ''}`}
                style={{ width: `${porcentaje}%` }}
              />
            </div>
            <span className={styles.progressLabel}>{porcentaje}%</span>
          </div>

          {/* Desglose por caja */}
          {Object.keys(stats.por_caja).length > 0 && (
            <div className={styles.cajasGrid}>
              {Object.entries(stats.por_caja).map(([caja, count]) => (
                <span
                  key={caja}
                  className={`${styles.cajaBadge} ${caja === cajaActiva ? styles.cajaBadgeActiva : ''}`}
                >
                  {caja}: {count}
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Scan Log */}
      <div className={styles.logSection}>
        <div className={styles.logHeader}>
          <BarChart3 size={16} />
          <span>Registro de escaneos ({scanLog.length})</span>
        </div>
        <div className={styles.logList}>
          {scanLog.length === 0 ? (
            <div className={styles.logEmpty}>
              Esperando escaneos...
            </div>
          ) : (
            scanLog.map((item) => (
              <div
                key={item.id}
                className={`${styles.logItem} ${styles[`log${item.type.charAt(0).toUpperCase() + item.type.slice(1)}`] || ''}`}
              >
                <span className={styles.logIcon}>
                  {item.type === 'success' && <CheckCircle size={14} />}
                  {item.type === 'duplicate' && <AlertCircle size={14} />}
                  {item.type === 'error' && <XCircle size={14} />}
                  {item.type === 'logistica_error' && <AlertCircle size={14} />}
                  {item.type === 'comando' && <Box size={14} />}
                  {item.type === 'anulado' && <Undo2 size={14} />}
                  {item.type === 'complete' && <CheckCircle size={14} />}
                </span>
                <span className={styles.logMessage}>{item.message}</span>
                <span className={styles.logTime}>
                  {item.time.toLocaleTimeString('es-AR', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })}
                </span>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
