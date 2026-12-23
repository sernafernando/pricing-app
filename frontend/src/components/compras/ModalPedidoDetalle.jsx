// ponytail: this file is 1200+ lines and already violates the ~200-line
// component-size convention. The genuine fix is splitting by section
// (OC detalle / factura / TC / faltantes → own files) — a move-only refactor
// touching every export and every test import. Bolting that onto a behavioural
// change would spend the review budget on churn and bury the diff. Revisit
// next time this file is touched for an unrelated reason.
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  X,
  Loader2,
  FileText,
  Send,
  Check,
  XCircle,
  Ban,
  RotateCcw,
  Wallet,
  CreditCard,
  AlertCircle,
  Pencil,
  Truck,
  Link2,
  Link2Off,
  Paperclip,
  Edit3,
  History,
  TrendingUp,
  Sliders,
  RotateCw,
  ScanSearch,
} from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import useComprasPedidos from '../../hooks/useComprasPedidos';
import api from '../../services/api';
import useRecepcionDeposito, { readFocusQuery } from '../../hooks/useRecepcionDeposito';
import AdjuntosPanel from './AdjuntosPanel';
import EstadoBadge from './_shared/EstadoBadge';
import { ejeProcesalLabel } from './_shared/ejeProcesalLabel';
import ModalVincularFactura from './ModalVincularFactura';
import ModalVincularOC from './ModalVincularOC';
import ModalCorregirPedido from './ModalCorregirPedido';
import PhoneTable from '../kit/PhoneTable';
import SellInsPedido from './SellInsPedido';
import styles from './ModalPedidoDetalle.module.css';

// Sin aprobar, un pedido devuelto para corregir tiene su sell in en pausa: cada uno trae qué pasa al aprobarlo.
const SIN_APROBAR = new Set(['rechazado', 'borrador', 'pendiente_aprobacion']);
const momentoDelSellIn = (estado) => {
  if (estado === 'cancelado') return 'anulado';
  return SIN_APROBAR.has(estado) ? 'aprobar' : 'vigente';
};

// Estados desde los que se puede corregir un pedido (feature D).
const ESTADOS_CORREGIBLES = new Set(['aprobado', 'pagado_parcial', 'pagado']);
// Metadata editable via PUT /pedidos/{id} (fecha_pago_estimada included post-aprobación).
const ESTADOS_FECHA_PAGO_EDITABLE = new Set(['borrador', 'aprobado', 'pagado_parcial', 'pagado']);

const toInputDate = (value) => {
  if (!value) return '';
  return String(value).split('T')[0];
};

const formatFechaPago = (value) => {
  if (!value) return '—';
  const [y, m, d] = String(value).split('T')[0].split('-');
  return y && m && d ? `${d}/${m}/${y}` : String(value);
};


const MATCH_STATUS_LABEL = {
  queued: 'Match en cola',
  running: 'Match en curso',
  done: 'Match listo',
  error: 'Match error',
  skipped: 'Match omitido',
};

const eventoIcon = (tipo) => {
  const t = (tipo || '').toLowerCase();
  if (t.includes('creado')) return FileText;
  if (t.includes('enviado') || t.includes('enviar')) return Send;
  if (t.includes('aprobado')) return Check;
  if (t.includes('rechaz')) return XCircle;
  if (t.includes('cancel')) return Ban;
  if (t.includes('reabier')) return RotateCcw;
  if (t.includes('pago') || t.includes('pagad')) return Wallet;
  if (t.includes('imputa')) return CreditCard;
  if (t.includes('editado') || t.includes('editar')) return Pencil;
  if (t.includes('etiqueta') || t.includes('envio')) return Truck;
  if (t.includes('match')) return Link2;
  return AlertCircle;
};

const formatDate = (isoStr) => {
  if (!isoStr) return '';
  try {
    const d = new Date(isoStr);
    return d.toLocaleString('es-AR', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
  } catch {
    return isoStr;
  }
};

const formatCurrency = (value, moneda = 'ARS') => {
  const num = Number(value) || 0;
  const prefix = moneda === 'USD' ? 'US$' : '$';
  return `${prefix}${num.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
};

/** Linked OC identities: relation `ocs[]` when present, else header first-link cache. */
const linkedOcTriples = (pedido) => {
  if (!pedido) return [];
  if (Array.isArray(pedido.ocs) && pedido.ocs.length > 0) return pedido.ocs;
  if (pedido.oc_poh_id != null) {
    return [
      {
        oc_comp_id: pedido.oc_comp_id,
        oc_bra_id: pedido.oc_bra_id,
        oc_poh_id: pedido.oc_poh_id,
      },
    ];
  }
  return [];
};

/** Linked ERP invoices: relation `facturas[]` when present, else header first-link cache. */
const linkedFacturas = (pedido) => {
  if (!pedido) return [];
  if (Array.isArray(pedido.facturas) && pedido.facturas.length > 0) return pedido.facturas;
  if (pedido.ct_transaction_id != null) {
    return [
      {
        ct_transaction_id: pedido.ct_transaction_id,
        fecha_factura: pedido.fecha_factura ?? null,
      },
    ];
  }
  return [];
};

// "Actualizar OC" summary: one sentence per OC with the line changes the backend returned.
const RESUMEN_ACCIONES = [
  ['quitada', 'línea quitada', 'líneas quitadas'],
  [
    'quitada_con_recepcion',
    'línea borrada en GBP con recepción (queda en 0)',
    'líneas borradas en GBP con recepción (quedan en 0)',
  ],
  ['cantidad_bajada', 'cantidad bajada', 'cantidades bajadas'],
  ['cantidad_subida', 'cantidad subida', 'cantidades subidas'],
  ['sobrante', 'sobrante marcado', 'sobrantes marcados'],
  ['agregada', 'línea agregada', 'líneas agregadas'],
  ['actualizada', 'línea con datos actualizados', 'líneas con datos actualizados'],
];

const resumenCambiosOc = (row) => {
  const cambios = row?.cambios || [];
  const partes = RESUMEN_ACCIONES.map(([accion, singular, plural]) => {
    const n = cambios.filter((c) => c?.accion === accion).length;
    return n > 0 ? `${n} ${n === 1 ? singular : plural}` : null;
  }).filter(Boolean);
  return `OC #${row?.oc_poh_id}: ${partes.length > 0 ? partes.join(', ') : 'sin cambios'}.`;
};

/** Group detalle lines into stacked OC blocks (one table per oc_poh_id). */
const ocDetalleBlocks = (ocDetalle) => {
  const lines = Array.isArray(ocDetalle?.lines) ? ocDetalle.lines : [];
  if (lines.length === 0) return [];
  const byPoh = new Map();
  lines.forEach((line) => {
    const poh =
      line.oc_poh_id != null
        ? line.oc_poh_id
        : ocDetalle.oc_poh_id;
    if (!byPoh.has(poh)) {
      byPoh.set(poh, {
        oc_comp_id: line.oc_comp_id ?? ocDetalle.oc_comp_id,
        oc_bra_id: line.oc_bra_id ?? ocDetalle.oc_bra_id,
        oc_poh_id: poh,
        lines: [],
      });
    }
    byPoh.get(poh).lines.push(line);
  });
  return Array.from(byPoh.values());
};

export default function ModalPedidoDetalle({ pedidoId, onClose }) {
  // Desestructurar función memoizada para evitar loop en useEffect.
  const {
    obtener: obtenerPedido,
    editar: editarPedido,
    desvincularFactura,
    desvinculaOc,
    fetchOcDetalle,
    syncOcs,
    editarSobrante,
    borrarSobrante,
  } = useComprasPedidos();
  const { resolverFaltantes } = useRecepcionDeposito();
  const { tienePermiso } = usePermisos();

  const canGestionar = tienePermiso('administracion.gestionar_ordenes_compra');
  const canAjustarTC = tienePermiso('administracion.ajustar_cc_proveedor_manual');
  // Owner 15/12: refreshing the OC of a controlled pedido, and correcting sobrantes, need their own permission.
  const canActualizarOcControlada = tienePermiso('administracion.actualizar_oc_controlada');

  const [pedido, setPedido] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [togglingFacturaRowId, setTogglingFacturaRowId] = useState(null);
  const [errorFacturaDoc, setErrorFacturaDoc] = useState(null);
  const [showVincularModal, setShowVincularModal] = useState(false);
  const [desvinculando, setDesvinculando] = useState(false);
  const [showCorregirModal, setShowCorregirModal] = useState(false);
  const [editingFechaPago, setEditingFechaPago] = useState(false);
  const [fechaPagoForm, setFechaPagoForm] = useState('');
  const [savingFechaPago, setSavingFechaPago] = useState(false);
  const [errorFechaPago, setErrorFechaPago] = useState(null);
  // Batch J — OC section state.
  const [showVincularOCModal, setShowVincularOCModal] = useState(false);
  const [desvinculandoOC, setDesvinculandoOC] = useState(false);
  const [syncingOC, setSyncingOC] = useState(false);
  const [errorOC, setErrorOC] = useState(null);
  const [successOC, setSuccessOC] = useState(null);
  const [ocDetalle, setOcDetalle] = useState(null);
  const [sobranteEditando, setSobranteEditando] = useState(null); // { id, valor }
  const [guardandoSobrante, setGuardandoSobrante] = useState(false);
  const [loadingOcDetalle, setLoadingOcDetalle] = useState(false);

  // F2 — ND/NC variance circuit.
  const [resolviendoVarianza, setResolviendoVarianza] = useState(false);
  const [errorVarianza, setErrorVarianza] = useState(null);

  const [resolveTexto, setResolveTexto] = useState('');
  const [resolviendoFaltantes, setResolviendoFaltantes] = useState(false);
  const [errorResolverFaltantes, setErrorResolverFaltantes] = useState(null);

  // F5 — Manual TC override editor.
  const [showTCEditor, setShowTCEditor] = useState(false);
  const [tcForm, setTCForm] = useState({ tipo_cambio: '', motivo: '' });
  const [savingTC, setSavingTC] = useState(false);
  const [errorTC, setErrorTC] = useState(null);

  const puedeCorregir =
    canGestionar && pedido && ESTADOS_CORREGIBLES.has(pedido.estado);
  const puedeEditarFechaPago =
    canGestionar && pedido && ESTADOS_FECHA_PAGO_EDITABLE.has(pedido.estado);

  const handleGuardarFechaPago = async () => {
    if (!pedido) return;
    const next = fechaPagoForm || null;
    const current = toInputDate(pedido.fecha_pago_estimada) || null;
    if (next === current) {
      setEditingFechaPago(false);
      setErrorFechaPago(null);
      return;
    }
    if (!next) {
      setErrorFechaPago('Indicá una fecha estimada de pago.');
      return;
    }
    setSavingFechaPago(true);
    setErrorFechaPago(null);
    try {
      const updated = await editarPedido(pedido.id, { fecha_pago_estimada: next });
      setPedido(updated);
      setEditingFechaPago(false);
    } catch (err) {
      setErrorFechaPago(
        err?.response?.data?.detail || err?.message || 'No se pudo guardar la fecha',
      );
    } finally {
      setSavingFechaPago(false);
    }
  };

  // Documentos ERP imputados (sub-batch 3.1).
  const [documentos, setDocumentos] = useState([]);
  const [loadingDocs, setLoadingDocs] = useState(false);

  const fetchDocumentos = useCallback(async (id) => {
    if (!id) return;
    setLoadingDocs(true);
    try {
      const { data } = await api.get(
        `/administracion/compras/pedidos/${id}/documentos-erp-imputados`
      );
      setDocumentos(Array.isArray(data) ? data : []);
    } catch {
      setDocumentos([]);
    } finally {
      setLoadingDocs(false);
    }
  }, []);

  const fetchDetalle = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await obtenerPedido(pedidoId);
      setPedido(data);
      fetchDocumentos(data?.id);
      // Batch J — fetch OC detalle if any OC is linked (N-OC via ocs[] or header cache)
      const hasOc =
        data?.id &&
        (data?.oc_poh_id != null ||
          (Array.isArray(data?.ocs) && data.ocs.length > 0));
      if (hasOc) {
        setLoadingOcDetalle(true);
        try {
          const detalle = await fetchOcDetalle(data.id);
          setOcDetalle(detalle);
        } catch {
          setOcDetalle(null);
        } finally {
          setLoadingOcDetalle(false);
        }
      } else {
        setOcDetalle(null);
      }
    } catch (err) {
      setError(err.response?.data?.detail || 'Error al cargar el pedido.');
    } finally {
      setLoading(false);
    }
  }, [obtenerPedido, pedidoId, fetchDocumentos, fetchOcDetalle]);

  useEffect(() => {
    fetchDetalle();
  }, [fetchDetalle]);

  const observacionesRef = useRef(null);
  useEffect(() => {
    if (!pedido || readFocusQuery() !== 'observaciones') return undefined;
    const node = observacionesRef.current;
    if (node) {
      node.scrollIntoView({ block: 'center' });
      if (typeof node.focus === 'function') node.focus();
    }
    return undefined;
  }, [pedido]);

  const handleDesvincular = useCallback(
    async (ctTransaction) => {
      if (!pedido?.id) return;
      try {
        setDesvinculando(true);
        setError(null);
        await desvincularFactura(pedido.id, ctTransaction);
        await fetchDetalle();
      } catch (err) {
        setError(err.response?.data?.detail || 'Error al desvincular la factura.');
      } finally {
        setDesvinculando(false);
      }
    },
    [desvincularFactura, pedido?.id, fetchDetalle]
  );

  const handleVincularClose = useCallback(
    (reload) => {
      setShowVincularModal(false);
      if (reload) fetchDetalle();
    },
    [fetchDetalle]
  );

  // Batch J — OC handlers
  const handleDesvinculaOC = useCallback(async () => {
    if (!pedido?.id) return;
    setDesvinculandoOC(true);
    setErrorOC(null);
    try {
      await desvinculaOc(pedido.id);
      setOcDetalle(null);
      await fetchDetalle();
    } catch (err) {
      setErrorOC(
        err.response?.data?.error?.message ||
          err.response?.data?.detail ||
          'Error al desvincular la OC.'
      );
    } finally {
      setDesvinculandoOC(false);
    }
  }, [desvinculaOc, pedido?.id, fetchDetalle]);

  const handleVinculaOC = useCallback(
    async (updatedPedido) => {
      setShowVincularOCModal(false);
      if (updatedPedido) setPedido(updatedPedido);
      await fetchDetalle();
    },
    [fetchDetalle]
  );

  const handleSyncOC = useCallback(async () => {
    if (!pedido?.id) return;
    setSyncingOC(true);
    setErrorOC(null);
    setSuccessOC(null);
    try {
      const result = await syncOcs(pedido.id);
      await fetchDetalle();
      const synced = Array.isArray(result?.synced) ? result.synced : [];
      // _upsert reports every existing row as "updated", so only line
      // additions/removals count as real changes.
      const lineChanges = synced.reduce((acc, row) => {
        const d = row?.detail || {};
        return acc + Number(d.created || 0) + Number(d.deleted || 0);
      }, 0);
      // Per-OC warnings: a skipped prune (GBP gave no line with pod_id) or
      // pruned lines that already had local arribos/ingresos.
      const warnings = [];
      synced.forEach((row) => {
        const oc = `OC #${row?.oc_poh_id}`;
        if (row?.prune_skipped) {
          warnings.push(`${oc}: el ERP no devolvió líneas válidas; no se quitaron líneas del detalle.`);
        }
        const orphanedPods = row?.deleted_pod_ids_with_local_activity || [];
        if (orphanedPods.length > 0) {
          warnings.push(
            `${oc}: se quitaron líneas borradas en GBP que tenían arribos cargados sin ingresos (pod_id: ${orphanedPods.join(', ')}). Revisá el progreso de esas líneas en Depósito.`
          );
        }
      });
      const hasSummary = synced.length > 0 && synced.every((row) => Array.isArray(row?.cambios));
      // Warnings show in addition to the change summary, never instead of it.
      if (warnings.length > 0) setErrorOC(warnings.join(' '));
      if (hasSummary) {
        setSuccessOC(synced.map(resumenCambiosOc).join(' '));
      } else {
        setSuccessOC(
          lineChanges > 0
            ? `OC actualizada desde el ERP (${lineChanges} línea${lineChanges === 1 ? '' : 's'} agregada${lineChanges === 1 ? '' : 's'} o quitada${lineChanges === 1 ? '' : 's'}).`
            : 'OC actualizada desde el ERP (sin altas ni bajas de líneas; revisá saldo si la línea quedó procesada en GBP).'
        );
      }
    } catch (err) {
      setErrorOC(
        err.response?.data?.detail ||
          err.response?.data?.error?.message ||
          'Error al actualizar la OC desde el ERP.'
      );
    } finally {
      setSyncingOC(false);
    }
  }, [syncOcs, pedido?.id, fetchDetalle]);

  // Feature D — al corregir se crea un clon. Cierra este modal y propaga el
  // ID del clon al padre para que abra el modal del clon (flujo fluido).
  const handleCorregirClose = useCallback(
    (clon) => {
      setShowCorregirModal(false);
      if (clon) {
        // `onClose(clon)` le dice al padre que recargue Y navegue al clon.
        // Firma backward-compatible: el padre venía usando `bool reload`.
        // Nuevos callers pueden leer el objeto clon para navegar.
        onClose({ reload: true, clonId: clon.id });
      }
    },
    [onClose]
  );

  // F2 — Resolve TC variance by creating and applying a ND or NC.
  const handleResolverVarianza = useCallback(async () => {
    if (!pedido) return;
    setResolviendoVarianza(true);
    setErrorVarianza(null);
    try {
      await api.post(
        `/administracion/compras/pedidos/${pedido.id}/resolver-varianza-tc`
      );
      // Reload the pedido so varianza_tc_pendiente and varianza_tc_neta update.
      onClose({ reload: true });
    } catch (err) {
      const msg =
        err?.response?.data?.detail ||
        'Error al resolver la varianza TC. Intente nuevamente.';
      setErrorVarianza(msg);
    } finally {
      setResolviendoVarianza(false);
    }
  }, [pedido, onClose]);

  // F5 — Submit a manual TC override (or clear it when tipo_cambio is null).
  const handleGuardarTC = useCallback(
    async (tipoCambioValue) => {
      if (!pedido) return;
      const motivo = (tcForm.motivo || '').trim();
      if (!motivo) {
        setErrorTC('El motivo es obligatorio.');
        return;
      }
      setSavingTC(true);
      setErrorTC(null);
      try {
        const { data } = await api.put(
          `/administracion/compras/pedidos/${pedido.id}/tipo-cambio`,
          { tipo_cambio: tipoCambioValue ?? null, motivo }
        );
        setPedido(data);
        setShowTCEditor(false);
        setTCForm({ tipo_cambio: '', motivo: '' });
      } catch (err) {
        setErrorTC(
          err?.response?.data?.detail || 'Error al actualizar el tipo de cambio.'
        );
      } finally {
        setSavingTC(false);
      }
    },
    [pedido, tcForm.motivo]
  );

  const handleSetTC = useCallback(
    async (e) => {
      e.preventDefault();
      const tc = parseFloat(tcForm.tipo_cambio);
      if (!Number.isFinite(tc) || tc <= 0) {
        setErrorTC('El tipo de cambio debe ser un número mayor a 0.');
        return;
      }
      await handleGuardarTC(tc);
    },
    [tcForm.tipo_cambio, handleGuardarTC]
  );

  const handleLimpiarTC = useCallback(async () => {
    if (!pedido) return;
    const motivo = (tcForm.motivo || '').trim();
    if (!motivo) {
      setErrorTC('El motivo es obligatorio para limpiar el override.');
      return;
    }
    await handleGuardarTC(null);
  }, [pedido, tcForm.motivo, handleGuardarTC]);

  const handleResolverFaltantes = useCallback(async () => {
    if (!pedido?.id) return;
    const texto = resolveTexto.trim();
    if (!texto) {
      setErrorResolverFaltantes('El texto de resolución es obligatorio.');
      return;
    }
    setResolviendoFaltantes(true);
    setErrorResolverFaltantes(null);
    try {
      const data = await resolverFaltantes(pedido.id, { texto });
      setPedido((prev) =>
        prev
          ? {
              ...prev,
              eje_procesal: 'faltantes_con_res',
              faltantes_resuelto_en: data?.faltantes_resuelto_en || prev.faltantes_resuelto_en,
            }
          : prev
      );
      setResolveTexto('');
    } catch (err) {
      setErrorResolverFaltantes(
        err.response?.data?.detail || 'Error al resolver faltantes.'
      );
    } finally {
      setResolviendoFaltantes(false);
    }
  }, [pedido?.id, resolveTexto, resolverFaltantes]);

  const handleNavegarAPedidoRelacionado = useCallback(
    (relacionadoId) => {
      if (!relacionadoId) return;
      // Cerrar este modal señalando al padre que abra el del relacionado.
      onClose({ reload: false, pedidoId: relacionadoId });
    },
    [onClose]
  );

  const handleToggleFacturaCargada = useCallback(
    async (row, cargada) => {
      if (!pedido?.id || !row?.id) return;
      setTogglingFacturaRowId(row.id);
      setErrorFacturaDoc(null);
      try {
        const { data } = await api.patch(
          `/administracion/compras/pedidos/${pedido.id}/factura-documentos/${row.id}`,
          { cargada }
        );
        setPedido((prev) => {
          if (!prev) return prev;
          const rows = (prev.factura_documentos || []).map((r) =>
            r.id === row.id ? { ...r, ...data } : r
          );
          return {
            ...prev,
            factura_documentos: rows,
            factura_cargada: rows.some((r) => r.cargada),
            tiene_numero_factura: rows.length > 0,
          };
        });
      } catch (err) {
        setErrorFacturaDoc(
          err.response?.data?.detail || 'Error al marcar la factura en ERP.'
        );
      } finally {
        setTogglingFacturaRowId(null);
      }
    },
    [pedido?.id]
  );

  const linkedOcs = linkedOcTriples(pedido);
  const facturasErp = linkedFacturas(pedido);
  const guardarSobrante = useCallback(
    async (sobranteId, cantidad) => {
      if (!pedido?.id) return;
      setGuardandoSobrante(true);
      setErrorOC(null);
      try {
        if (cantidad === null) {
          await borrarSobrante(pedido.id, sobranteId);
        } else {
          await editarSobrante(pedido.id, sobranteId, cantidad);
        }
        setSobranteEditando(null);
        await fetchDetalle();
      } catch (err) {
        // A 422 carries a list of validation errors: only a plain string is shown as is.
        const mensaje = [err.response?.data?.detail, err.response?.data?.error?.message].find(
          (m) => typeof m === 'string' && m.length > 0
        );
        setErrorOC(mensaje || 'No se pudo corregir el sobrante.');
      } finally {
        setGuardandoSobrante(false);
      }
    },
    [pedido?.id, borrarSobrante, editarSobrante, fetchDetalle]
  );

  const ocBlocks = ocDetalleBlocks(ocDetalle);
  const canVincularOc = Boolean(pedido && canGestionar && pedido.tipo !== 'servicio');
  // Owner 15/12: on a controlled pedido it needs "Actualizar OC controlada"; without it, blocked as before.
  const syncOcBloqueado =
    ['controlado', 'con_faltantes'].includes(pedido?.estado) && !canActualizarOcControlada;
  const syncOcTitle = syncOcBloqueado
    ? 'El pedido ya fue controlado: actualizar su OC requiere el permiso "Actualizar OC controlada"'
    : 'Actualizar líneas/saldos desde el ERP: solo toca las líneas que cambiaron en GBP; las unidades nuevas quedan pendientes y, si una línea baja por debajo de lo recibido, el exceso queda como sobrante';

  return (
    <div className={styles.modalOverlay}>
      <div className={styles.modalContent}>
        <div className={styles.modalHeader}>
          <span className={styles.modalTitle}>
            {pedido ? `Pedido ${pedido.numero}` : 'Detalle del pedido'}
          </span>
          <button
            className={styles.modalCloseBtn}
            onClick={() => onClose(false)}
            aria-label="Cerrar"
            type="button"
          >
            <X size={18} />
          </button>
        </div>

        <div className={styles.modalBody}>
        {loading && (
          <div className={styles.centered}>
            <Loader2 size={20} className={styles.spin} /> Cargando...
          </div>
        )}
        {error && <div className={styles.errorBanner}>{error}</div>}

        {pedido && !loading && (
          <>
            <SellInsPedido sellIns={pedido.sell_ins} momento={momentoDelSellIn(pedido.estado)} />

            {/* ── Info block ── */}
            <div className={styles.infoGrid}>
              <div>
                <span className={styles.infoLabel}>Estado</span>
                <div className={styles.infoValue}>
                  <EstadoBadge
                    variant="pedido"
                    ejePago
                    estado={pedido.estado}
                    pagadoEn={pedido.pagado_en}
                    saldo={pedido.saldo_pendiente}
                    size="md"
                  />
                </div>
              </div>
              <div>
                <span className={styles.infoLabel}>Proceso</span>
                <div className={styles.infoValue}>
                  {ejeProcesalLabel(
                    pedido.eje_procesal,
                    Boolean(pedido.requiere_envio),
                    Boolean(pedido.arribo_en_curso),
                  )}
                </div>
                <div className={styles.chipRow}>
                  {pedido.oc_vinculada && (
                    <span className={styles.chip}>
                      <Link2 size={11} aria-hidden="true" />
                      OC
                    </span>
                  )}
                  {pedido.tiene_numero_factura && !pedido.factura_cargada && (
                    <span className={styles.chipMuted} data-testid="chip-numero-factura">
                      <FileText size={11} aria-hidden="true" />
                      Número
                    </span>
                  )}
                  {pedido.factura_cargada && (
                    <span className={styles.chip} data-testid="chip-factura-cargada">
                      <FileText size={11} aria-hidden="true" />
                      Factura
                    </span>
                  )}
                  {pedido.oc_match_status && (
                    <span className={styles.chip}>
                      <ScanSearch size={11} aria-hidden="true" />
                      {MATCH_STATUS_LABEL[pedido.oc_match_status] || pedido.oc_match_status}
                    </span>
                  )}
                </div>
              </div>
              <div>
                <span className={styles.infoLabel}>Empresa</span>
                <strong className={styles.infoValue}>
                  {pedido.empresa_nombre || `#${pedido.empresa_id}`}
                </strong>
              </div>
              <div>
                <span className={styles.infoLabel}>Proveedor</span>
                <strong className={styles.infoValue}>
                  {pedido.proveedor_nombre || `#${pedido.proveedor_id}`}
                </strong>
              </div>
              <div>
                <span className={styles.infoLabel}>Moneda</span>
                <strong className={styles.infoValue}>{pedido.moneda}</strong>
              </div>
              <div>
                <span className={styles.infoLabel}>Total pedido</span>
                {pedido.moneda === 'USD' && pedido.tipo_cambio ? (
                  <>
                    <strong className={styles.infoValue}>
                      {formatCurrency(
                        Number(pedido.monto) * Number(pedido.tipo_cambio),
                        'ARS'
                      )}
                    </strong>
                    <div className={styles.infoSubvalue}>
                      {formatCurrency(pedido.monto, 'USD')} @{' '}
                      {Number(pedido.tipo_cambio).toLocaleString('es-AR', {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 4,
                      })}
                    </div>
                  </>
                ) : (
                  <strong className={styles.infoValue}>
                    {formatCurrency(pedido.monto, pedido.moneda)}
                  </strong>
                )}
              </div>
              {pedido.saldo_pendiente !== null && pedido.saldo_pendiente !== undefined && (
                <div>
                  <span className={styles.infoLabel}>Saldo pendiente</span>
                  {pedido.moneda === 'USD' && pedido.tipo_cambio ? (
                    <>
                      <strong className={styles.infoValue}>
                        {formatCurrency(
                          Number(pedido.saldo_pendiente) * Number(pedido.tipo_cambio),
                          'ARS'
                        )}
                      </strong>
                      <div className={styles.infoSubvalue}>
                        {formatCurrency(pedido.saldo_pendiente, 'USD')} @ TC actual
                      </div>
                    </>
                  ) : (
                    <strong className={styles.infoValue}>
                      {formatCurrency(pedido.saldo_pendiente, pedido.moneda)}
                    </strong>
                  )}
                </div>
              )}
              {pedido.moneda === 'USD' && (
                <div>
                  <span className={styles.infoLabel}>TC efectivo</span>
                  <div className={styles.tcRow}>
                    <strong className={styles.infoValue}>
                      {pedido.tipo_cambio
                        ? `$${Number(pedido.tipo_cambio).toLocaleString('es-AR', {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 4,
                          })} / USD`
                        : '—'}
                    </strong>
                    {/* F5 — Manual badge */}
                    {pedido.tipo_cambio_es_manual && (
                      <span className={styles.badgeManual}>Manual</span>
                    )}
                    {/* F5 — Edit TC button (permission-gated) */}
                    {canAjustarTC && !showTCEditor && (
                      <button
                        type="button"
                        className={styles.btnGhost}
                        onClick={() => {
                          setTCForm({
                            tipo_cambio: pedido.tipo_cambio
                              ? String(pedido.tipo_cambio)
                              : '',
                            motivo: '',
                          });
                          setErrorTC(null);
                          setShowTCEditor(true);
                        }}
                        title="Editar tipo de cambio manual"
                      >
                        <Sliders size={12} />
                        Editar TC
                      </button>
                    )}
                  </div>
                  {/* F1 — Show TC original when it differs from effective TC */}
                  {pedido.tipo_cambio_original &&
                    pedido.tipo_cambio &&
                    Number(pedido.tipo_cambio_original) !== Number(pedido.tipo_cambio) && (
                      <div className={styles.infoSubvalue}>
                        TC aprobación: $
                        {Number(pedido.tipo_cambio_original).toLocaleString('es-AR', {
                          minimumFractionDigits: 2,
                          maximumFractionDigits: 4,
                        })}{' '}
                        / USD
                      </div>
                    )}
                </div>
              )}
              {/* F5 — TC editor inline form (shown when editing) */}
              {pedido.moneda === 'USD' && showTCEditor && canAjustarTC && (
                <div className={styles.tcEditorBlock}>
                  <form onSubmit={handleSetTC} className={styles.tcEditorForm}>
                    <div className={styles.tcEditorRow}>
                      <div className={styles.tcEditorField}>
                        <label className={styles.tcEditorLabel}>
                          Nuevo TC (ARS/USD)
                        </label>
                        <input
                          type="number"
                          step="0.0001"
                          min="0.0001"
                          className={styles.tcEditorInput}
                          value={tcForm.tipo_cambio}
                          onChange={(e) =>
                            setTCForm((f) => ({ ...f, tipo_cambio: e.target.value }))
                          }
                          placeholder="Ej: 1430.00"
                          disabled={savingTC}
                        />
                      </div>
                      <div className={styles.tcEditorField}>
                        <label className={styles.tcEditorLabel}>
                          Motivo <span className={styles.tcAsterisk}>*</span>
                        </label>
                        <input
                          type="text"
                          className={styles.tcEditorInput}
                          value={tcForm.motivo}
                          onChange={(e) =>
                            setTCForm((f) => ({ ...f, motivo: e.target.value }))
                          }
                          placeholder="Motivo del ajuste..."
                          maxLength={500}
                          disabled={savingTC}
                        />
                      </div>
                    </div>
                    {errorTC && (
                      <div className={styles.tcEditorError}>{errorTC}</div>
                    )}
                    <div className={styles.tcEditorActions}>
                      <button
                        type="submit"
                        className={styles.btnPrimaryInline}
                        disabled={savingTC}
                      >
                        {savingTC ? (
                          <Loader2 size={12} className={styles.spin} />
                        ) : (
                          <Sliders size={12} />
                        )}
                        Fijar TC manual
                      </button>
                      {/* F5 — Clear override: revert to weighted/original */}
                      {pedido.tipo_cambio_es_manual && (
                        <button
                          type="button"
                          className={styles.btnGhost}
                          onClick={handleLimpiarTC}
                          disabled={savingTC}
                          title="Limpia el override y vuelve al TC automático (ponderado Caso-A o de aprobación)"
                        >
                          {savingTC ? (
                            <Loader2 size={12} className={styles.spin} />
                          ) : (
                            <RotateCw size={12} />
                          )}
                          Volver a TC automático
                        </button>
                      )}
                      <button
                        type="button"
                        className={styles.btnGhost}
                        onClick={() => {
                          setShowTCEditor(false);
                          setErrorTC(null);
                        }}
                        disabled={savingTC}
                      >
                        Cancelar
                      </button>
                    </div>
                  </form>
                </div>
              )}
              <div>
                <span className={styles.infoLabel}>Plazo (PM)</span>
                <strong className={styles.infoValue}>{pedido.fecha_pago_texto || '—'}</strong>
              </div>
              <div>
                <span className={styles.infoLabel}>Fecha pago estimada</span>
                {editingFechaPago ? (
                  <div className={styles.fechaPagoEditor}>
                    <input
                      type="date"
                      className={styles.fechaPagoInput}
                      value={fechaPagoForm}
                      onChange={(e) => setFechaPagoForm(e.target.value)}
                      disabled={savingFechaPago}
                      aria-label="Fecha de pago estimada"
                    />
                    <div className={styles.fechaPagoActions}>
                      <button
                        type="button"
                        className={styles.btnPrimaryInline}
                        onClick={handleGuardarFechaPago}
                        disabled={savingFechaPago}
                      >
                        {savingFechaPago ? (
                          <Loader2 size={12} className={styles.spin} />
                        ) : (
                          <Check size={12} />
                        )}
                        Guardar
                      </button>
                      <button
                        type="button"
                        className={styles.btnGhost}
                        disabled={savingFechaPago}
                        onClick={() => {
                          setEditingFechaPago(false);
                          setErrorFechaPago(null);
                          setFechaPagoForm(toInputDate(pedido.fecha_pago_estimada));
                        }}
                      >
                        Cancelar
                      </button>
                    </div>
                    {errorFechaPago && (
                      <div className={styles.errorBanner} role="alert">
                        {errorFechaPago}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className={styles.fechaPagoReadonly}>
                    <strong className={styles.infoValue}>
                      {formatFechaPago(pedido.fecha_pago_estimada)}
                    </strong>
                    {puedeEditarFechaPago && (
                      <button
                        type="button"
                        className={styles.btnGhost}
                        title="Editar fecha de pago estimada (Órdenes de pago la usan)"
                        onClick={() => {
                          setFechaPagoForm(toInputDate(pedido.fecha_pago_estimada));
                          setErrorFechaPago(null);
                          setEditingFechaPago(true);
                        }}
                      >
                        <Pencil size={12} />
                        Editar
                      </button>
                    )}
                  </div>
                )}
              </div>
              <div>
                <span className={styles.infoLabel}>Requiere envío</span>
                <strong className={styles.infoValue}>
                  {pedido.requiere_envio ? 'Sí' : 'No'}
                </strong>
              </div>
              <div>
                <span className={styles.infoLabel}>N° Factura</span>
                <strong className={styles.infoValue}>{pedido.numero_factura || '—'}</strong>
              </div>
              <div>
                <span className={styles.infoLabel}>Factura/s</span>
                {(pedido.factura_documentos || []).length > 0 ? (
                  <ul className={styles.facturaDocList}>
                    {(pedido.factura_documentos || []).map((row) => {
                      const vinculoPendiente =
                        row.cargada &&
                        ['sin_match', 'ambiguo', 'sin_mapeo'].includes(row.auto_vinculo_estado);
                      return (
                      <li key={row.id} className={styles.facturaDocRow}>
                        <strong className={styles.facturaDocNumero}>{row.numero}</strong>
                        <label className={styles.checkboxLabel}>
                          <input
                            type="checkbox"
                            checked={Boolean(row.cargada)}
                            disabled={!canGestionar || togglingFacturaRowId === row.id}
                            onChange={(e) =>
                              handleToggleFacturaCargada(row, e.target.checked)
                            }
                            aria-label={`Cargada en ERP ${row.numero}`}
                          />
                          Cargada en ERP
                        </label>
                        {vinculoPendiente && (
                          <button
                            type="button"
                            className={styles.badgeVinculoPendiente}
                            title={
                              row.auto_vinculo_estado === 'ambiguo'
                                ? 'Hay más de una factura ERP con ese número — vinculá a mano'
                                : row.auto_vinculo_estado === 'sin_mapeo'
                                  ? 'Falta mapeo empresa/proveedor ERP'
                                  : 'No se encontró la factura en el espejo ERP'
                            }
                            onClick={() => canGestionar && setShowVincularModal(true)}
                            disabled={!canGestionar}
                          >
                            <AlertCircle size={11} />
                            Pendiente vínculo ERP
                          </button>
                        )}
                      </li>
                      );
                    })}
                  </ul>
                ) : (
                  <strong className={styles.infoValue}>
                    {pedido.facturas_documento || '—'}
                  </strong>
                )}
                {errorFacturaDoc && (
                  <div className={styles.facturaDocError}>{errorFacturaDoc}</div>
                )}
              </div>
              <div>
                <span className={styles.infoLabel}>Pedido/s</span>
                <strong className={styles.infoValue}>{pedido.pedidos_documento || '—'}</strong>
              </div>
              {facturasErp.length > 0 && (
                <div>
                  <span className={styles.infoLabel}>Facturas ERP</span>
                  <strong className={styles.infoValue}>
                    {facturasErp.map((f, i) => (
                      <span key={f.ct_transaction_id}>
                        {i > 0 ? ', ' : ''}
                        {f.ct_docnumber || `GBP #${f.ct_transaction_id}`}
                      </span>
                    ))}
                  </strong>
                </div>
              )}
            </div>

            {/* ── Chips de correcciones (feature D, bidireccional) ── */}
            {(pedido.corregido_desde_id || pedido.corregido_a_id) && (
              <div className={styles.correctionChips}>
                {pedido.corregido_desde_id && (
                  <button
                    type="button"
                    className={styles.chipCorrection}
                    onClick={() =>
                      handleNavegarAPedidoRelacionado(pedido.corregido_desde_id)
                    }
                    title="Ver el pedido original desde el que se corrigió este"
                  >
                    <History size={14} />
                    Corregido desde pedido #{pedido.corregido_desde_id} (ver original)
                  </button>
                )}
                {pedido.corregido_a_id && (
                  <button
                    type="button"
                    className={styles.chipCorrection}
                    onClick={() =>
                      handleNavegarAPedidoRelacionado(pedido.corregido_a_id)
                    }
                    title="Ver la versión corregida de este pedido"
                  >
                    <History size={14} />
                    Corregido en pedido #{pedido.corregido_a_id} (ver versión corregida)
                  </button>
                )}
              </div>
            )}

            <h3 className={styles.sectionTitle} id="pedido-observaciones" ref={observacionesRef} tabIndex={-1}>
              Observaciones
            </h3>
            <div className={styles.emptySection}>
              {pedido.observaciones && String(pedido.observaciones).trim() !== ''
                ? pedido.observaciones
                : 'Sin observaciones.'}
            </div>

            {pedido.eje_procesal === 'faltantes_sin_res' && (
              <div className={styles.resolveFaltantesBlock}>
                <label className={styles.resolveFaltantesLabel} htmlFor="resolver-faltantes-texto">
                  Resolución de faltantes <span className={styles.tcAsterisk}>*</span>
                </label>
                <textarea
                  id="resolver-faltantes-texto"
                  className={styles.resolveFaltantesTextarea}
                  value={resolveTexto}
                  onChange={(e) => {
                    setResolveTexto(e.target.value);
                    if (errorResolverFaltantes) setErrorResolverFaltantes(null);
                  }}
                  placeholder="Describí la resolución para depósito…"
                  required
                  disabled={resolviendoFaltantes}
                  rows={3}
                />
                {errorResolverFaltantes && (
                  <div className={styles.resolveFaltantesError} role="alert">
                    {errorResolverFaltantes}
                  </div>
                )}
                <button
                  type="button"
                  className={styles.btnPrimaryInline}
                  onClick={handleResolverFaltantes}
                  disabled={resolviendoFaltantes || !resolveTexto.trim()}
                >
                  {resolviendoFaltantes ? (
                    <Loader2 size={12} className={styles.spin} />
                  ) : (
                    <Check size={12} />
                  )}
                  Resolver faltantes
                </button>
              </div>
            )}

            {/* ── Facturas del ERP (M:N) ── */}
            <h3 className={styles.sectionTitle}>
              <Link2 size={14} /> Facturas del ERP
            </h3>
            <div className={styles.facturaBlock}>
              {facturasErp.length > 0 ? (
                <div className={styles.facturaVinculada}>
                  <div className={styles.facturaInfo}>
                    <ul className={styles.facturaList}>
                      {facturasErp.map((f) => (
                        <li key={f.ct_transaction_id} className={styles.facturaListItem}>
                          <span className={styles.facturaMain}>
                            {f.ct_docnumber ? (
                              <>
                                Factura <strong>{f.ct_docnumber}</strong>
                              </>
                            ) : (
                              'Factura ERP'
                            )}
                            {f.fecha_factura ? (
                              <span className={styles.facturaSub}> · {f.fecha_factura}</span>
                            ) : null}
                            <span className={styles.facturaSub}>
                              {' '}
                              · GBP #{f.ct_transaction_id}
                            </span>
                          </span>
                          {canGestionar && (
                            <button
                              type="button"
                              className={styles.btnGhost}
                              onClick={() => handleDesvincular(f.ct_transaction_id)}
                              disabled={desvinculando}
                              title="Desvincular esta factura (no revierte ajustes previos)"
                            >
                              {desvinculando ? (
                                <Loader2 size={14} className={styles.spin} />
                              ) : (
                                <Link2Off size={14} />
                              )}
                              Desvincular
                            </button>
                          )}
                        </li>
                      ))}
                    </ul>
                    {pedido.numero_factura && (
                      <span className={styles.facturaSub}>
                        Nº factura (legacy): {pedido.numero_factura}
                      </span>
                    )}
                  </div>
                  {canGestionar && (
                    <button
                      type="button"
                      className={styles.btnPrimaryInline}
                      onClick={() => setShowVincularModal(true)}
                    >
                      <Link2 size={14} /> Vincular otra
                    </button>
                  )}
                </div>
              ) : (
                <div className={styles.facturaNoVinculada}>
                  <span className={styles.emptyHint}>
                    Sin factura ERP vinculada.
                  </span>
                  {canGestionar && (
                    <button
                      type="button"
                      className={styles.btnPrimaryInline}
                      onClick={() => setShowVincularModal(true)}
                    >
                      <Link2 size={14} /> Vincular factura
                    </button>
                  )}
                </div>
              )}
            </div>

            {/* ── Orden de compra ERP (Batch J) ── */}
            <h3 className={styles.sectionTitle}>
              <Link2 size={14} /> Orden de compra ERP
            </h3>
            {errorOC && (
              <div className={styles.errorBanner}>
                <AlertCircle size={14} /> {errorOC}
              </div>
            )}
            {successOC && (
              <div className={styles.successBanner} role="status">
                {successOC}
              </div>
            )}
            <div className={styles.facturaBlock}>
              {linkedOcs.length > 0 ? (
                <div className={styles.facturaVinculada}>
                  <div className={styles.facturaInfo}>
                    <span className={styles.facturaMain}>
                      Vinculada a OC{' '}
                      {linkedOcs.map((oc, i) => (
                        <span key={`${oc.oc_comp_id}-${oc.oc_bra_id}-${oc.oc_poh_id}`}>
                          {i > 0 ? ', ' : ''}
                          <strong>#{oc.oc_poh_id}</strong>
                        </span>
                      ))}
                    </span>
                    <span className={styles.facturaSub}>
                      {linkedOcs
                        .map((oc) => `comp_id=${oc.oc_comp_id} | bra_id=${oc.oc_bra_id}`)
                        .join(' · ')}
                    </span>
                  </div>
                  <div className={styles.ocActionCluster}>
                    {canGestionar && (
                      <button
                        type="button"
                        className={styles.btnGhost}
                        onClick={handleSyncOC}
                        disabled={syncingOC || desvinculandoOC || syncOcBloqueado}
                        title={syncOcTitle}
                      >
                        {syncingOC ? (
                          <Loader2 size={14} className={styles.spin} />
                        ) : (
                          <RotateCw size={14} />
                        )}
                        Actualizar OC
                      </button>
                    )}
                    {canVincularOc && (
                      <button
                        type="button"
                        className={styles.btnPrimaryInline}
                        onClick={() => setShowVincularOCModal(true)}
                      >
                        <Link2 size={14} /> Vincular OC
                      </button>
                    )}
                    {canGestionar && (
                      <button
                        type="button"
                        className={styles.btnGhost}
                        onClick={handleDesvinculaOC}
                        disabled={desvinculandoOC || syncingOC}
                        title="Desvincular OC"
                      >
                        {desvinculandoOC ? (
                          <Loader2 size={14} className={styles.spin} />
                        ) : (
                          <Link2Off size={14} />
                        )}
                        Desvincular OC
                      </button>
                    )}
                  </div>
                </div>
              ) : (
                <div className={styles.facturaNoVinculada}>
                  <span className={styles.emptyHint}>Sin OC del ERP vinculada.</span>
                  {canVincularOc && (
                    <button
                      type="button"
                      className={styles.btnPrimaryInline}
                      onClick={() => setShowVincularOCModal(true)}
                    >
                      <Link2 size={14} /> Vincular OC
                    </button>
                  )}
                </div>
              )}
            </div>

            {/* OC detalle (read-only): código + descripción; one table per linked OC */}
            {linkedOcs.length > 0 && (
              <>
                {loadingOcDetalle ? (
                  <div className={styles.centered}>
                    <Loader2 size={14} className={styles.spin} /> Cargando desglose OC…
                  </div>
                ) : ocBlocks.length > 0 ? (
                  ocBlocks.map((block) => (
                    <div key={`${block.oc_comp_id}-${block.oc_bra_id}-${block.oc_poh_id}`} className={styles.ocDetalleBlock}>
                      <h4 className={styles.ocDetalleTitle}>OC #{block.oc_poh_id}</h4>
                      <PhoneTable className={styles.tableWrapper}>
                        <table className={styles.table}>
                          <caption className="sr-only">
                            Ítems de la OC #{block.oc_poh_id} (solo lectura)
                          </caption>
                          <thead>
                            <tr>
                              <th>Código</th>
                              <th>Descripción</th>
                              <th className={styles.thCenter}>Qty OC</th>
                              <th className={styles.thCenter}>Saldo pendiente</th>
                              <th className={styles.thCenter}>Sobrante</th>
                              <th className={styles.thCenter}>GBP</th>
                            </tr>
                          </thead>
                          <tbody>
                            {block.lines.map((line) => (
                              <tr key={`${block.oc_poh_id}-${line.pod_id}`}>
                                <td className={styles.itemCodigo}>
                                  {line.item_code ? `#${line.item_code}` : '—'}
                                </td>
                                <td>
                                  <span className={styles.itemNombre} title={line.item_nombre || undefined}>
                                    {line.item_nombre || '—'}
                                  </span>
                                </td>
                                <td className={styles.tdCenter}>
                                  {Number(line.pod_qty ?? 0).toLocaleString('es-AR')}
                                </td>
                                <td className={styles.tdCenter}>
                                  {Number(line.saldo_pendiente ?? 0).toLocaleString('es-AR')}
                                </td>
                                <td className={styles.tdCenter}>
                                  {sobranteEditando?.id === line.sobrante_id && line.sobrante_id != null ? (
                                    <span className={styles.sobranteEdicion}>
                                      <input
                                        type="number"
                                        min="1"
                                        step="1"
                                        className={styles.sobranteInput}
                                        aria-label={`Sobrante de ${line.item_nombre || line.pod_id}`}
                                        value={sobranteEditando.valor}
                                        onChange={(e) =>
                                          setSobranteEditando({ id: line.sobrante_id, valor: e.target.value })
                                        }
                                      />
                                      <button
                                        type="button"
                                        className={styles.btnGhost}
                                        aria-label="Guardar sobrante"
                                        disabled={
                                          guardandoSobrante ||
                                          !Number.isInteger(Number(sobranteEditando.valor)) ||
                                          !(Number(sobranteEditando.valor) > 0)
                                        }
                                        onClick={() =>
                                          guardarSobrante(line.sobrante_id, Number(sobranteEditando.valor))
                                        }
                                      >
                                        Guardar
                                      </button>
                                      <button
                                        type="button"
                                        className={styles.btnGhost}
                                        onClick={() => setSobranteEditando(null)}
                                      >
                                        Cancelar
                                      </button>
                                    </span>
                                  ) : Number(line.sobrante ?? 0) > 0 ? (
                                    <span className={styles.sobranteEdicion}>
                                      <span title="Unidades recibidas por encima de la cantidad actual de la OC">
                                        {Number(line.sobrante).toLocaleString('es-AR')}
                                      </span>
                                      {canActualizarOcControlada && line.sobrante_id != null && (
                                        <>
                                          <button
                                            type="button"
                                            className={styles.btnGhost}
                                            aria-label={`Corregir sobrante de ${line.item_nombre || line.pod_id}`}
                                            onClick={() =>
                                              setSobranteEditando({
                                                id: line.sobrante_id,
                                                valor: String(Number(line.sobrante)),
                                              })
                                            }
                                          >
                                            Corregir
                                          </button>
                                          <button
                                            type="button"
                                            className={styles.btnGhost}
                                            aria-label={`Quitar sobrante de ${line.item_nombre || line.pod_id}`}
                                            disabled={guardandoSobrante}
                                            onClick={() => guardarSobrante(line.sobrante_id, null)}
                                          >
                                            Quitar
                                          </button>
                                        </>
                                      )}
                                    </span>
                                  ) : (
                                    '—'
                                  )}
                                </td>
                                <td className={styles.tdCenter}>
                                  {line.pod_isprocessed ? (
                                    <span className={styles.chipProcesadoGbp} title="Línea procesada en GBP">
                                      Procesada
                                    </span>
                                  ) : (
                                    '—'
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </PhoneTable>
                    </div>
                  ))
                ) : ocDetalle ? (
                  <div className={styles.emptySection}>Sin líneas de detalle disponibles.</div>
                ) : null}
              </>
            )}

            {/* ── Documentos ERP imputados (sub-batch 3) ── */}
            <h3 className={styles.sectionTitle}>
              <FileText size={14} /> Documentos imputados ({documentos.length})
            </h3>
            {loadingDocs ? (
              <div className={styles.centered}>
                <Loader2 size={16} className={styles.spin} /> Cargando documentos...
              </div>
            ) : documentos.length === 0 ? (
              <div className={styles.emptySection}>
                Sin documentos imputados aún. Se listan acá las OPs, NCs y facturas que
                se fueron imputando al pedido.
              </div>
            ) : (
              <PhoneTable className={styles.tableWrapper} fixed={2}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>Tipo</th>
                      <th>Número</th>
                      <th>Fecha</th>
                      <th className={styles.thRight}>Monto imputado</th>
                      <th>Estado</th>
                    </tr>
                  </thead>
                  <tbody>
                    {documentos.map((d, i) => (
                      <tr key={`${d.origen_tipo}-${d.origen_id}-${i}`}>
                        <td className={styles.tdSecondary}>{d.descripcion || d.origen_tipo}</td>
                        <td className={styles.tdMono}>{d.numero || `#${d.origen_id}`}</td>
                        <td className={styles.tdSecondary}>
                          {d.fecha ? formatDate(d.fecha) : '—'}
                        </td>
                        <td className={styles.tdRight}>
                          {formatCurrency(d.monto_imputado, d.moneda_imputada)}
                        </td>
                        <td>{d.estado || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </PhoneTable>
            )}

            {/* ── Adjuntos ── */}
            <h3 className={styles.sectionTitle}>
              <Paperclip size={14} /> Adjuntos
            </h3>
            <AdjuntosPanel
              entidadTipo="pedido_compra"
              entidadId={pedido.id}
              canManage={canGestionar}
            />

            {/* ── Imputaciones ── */}
            <h3 className={styles.sectionTitle}>
              Imputaciones ({pedido.imputaciones?.length || 0})
            </h3>
            {(!pedido.imputaciones || pedido.imputaciones.length === 0) ? (
              <div className={styles.emptySection}>Sin imputaciones aún.</div>
            ) : (
              <PhoneTable className={styles.tableWrapper} fixed={2}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Origen</th>
                      <th className={styles.thRight}>Monto</th>
                      <th>Moneda</th>
                      <th>Fecha</th>
                      <th>Reversal</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pedido.imputaciones.map((i) => (
                      <tr key={i.id}>
                        <td className={styles.tdMono}>#{i.id}</td>
                        <td>
                          {i.origen_descripcion || `${i.origen_tipo} #${i.origen_id}`}
                        </td>
                        <td className={styles.tdRight}>
                          {formatCurrency(i.monto_imputado, i.moneda_imputada)}
                        </td>
                        <td>{i.moneda_imputada}</td>
                        <td className={styles.tdSecondary}>{formatDate(i.created_at)}</td>
                        <td>
                          {i.es_reversal ? (
                            <span className={styles.badgeReversal}>Reversal</span>
                          ) : (
                            '—'
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </PhoneTable>
            )}

            {/* ── Timeline de eventos (sección entera colapsable) ── */}
            <details className={styles.timelineSection}>
              <summary className={styles.timelineSectionSummary}>
                Timeline ({pedido.eventos?.length || 0})
              </summary>
              {!pedido.eventos || pedido.eventos.length === 0 ? (
                <div className={styles.emptySection}>Sin eventos.</div>
              ) : (
                <ul className={styles.timeline}>
                  {pedido.eventos.map((ev) => {
                    const Icon = eventoIcon(ev.tipo);
                    return (
                      <li key={ev.id} className={styles.timelineItem}>
                        <div className={styles.timelineIcon}>
                          <Icon size={14} />
                        </div>
                        <div className={styles.timelineBody}>
                          <div className={styles.timelineHeader}>
                            <span className={styles.timelineType}>{ev.tipo}</span>
                            <span className={styles.timelineDate}>{formatDate(ev.created_at)}</span>
                          </div>
                          <div className={styles.timelineMeta}>
                            {ev.usuario_nombre || `Usuario #${ev.usuario_id}`}
                          </div>
                          {ev.payload && Object.keys(ev.payload).length > 0 && (
                            <details className={styles.timelinePayloadDetails}>
                              <summary className={styles.timelinePayloadSummary}>
                                Ver detalle
                              </summary>
                              <pre className={styles.timelinePayload}>
                                {JSON.stringify(ev.payload, null, 2)}
                              </pre>
                            </details>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </details>
          </>
        )}

        {/* F2 — TC variance legend + resolver action */}
        {pedido && pedido.varianza_tc_pendiente && (
          <div className={styles.varianzaAlert}>
            <TrendingUp size={14} />
            <span>
              Falta aplicar ND/NC por varianza TC:{' '}
              <strong>
                {Number(pedido.varianza_tc_neta) > 0 ? '+' : ''}
                {Number(pedido.varianza_tc_neta).toLocaleString('es-AR', {
                  style: 'currency',
                  currency: 'ARS',
                  minimumFractionDigits: 2,
                })}
              </strong>
            </span>
            {errorVarianza && (
              <span className={styles.varianzaError}>{errorVarianza}</span>
            )}
          </div>
        )}
        </div>

        <div className={styles.formActions}>
          {/* F2 — Show resolver button when variance is pending and user can manage */}
          {canGestionar && pedido && pedido.varianza_tc_pendiente && (
            <button
              type="button"
              className={styles.btnVarianza}
              onClick={handleResolverVarianza}
              disabled={resolviendoVarianza}
              title="Crear y aplicar automáticamente la ND o NC de varianza TC"
            >
              {resolviendoVarianza ? (
                <Loader2 size={14} className={styles.spin} />
              ) : (
                <TrendingUp size={14} />
              )}
              Resolver varianza TC
            </button>
          )}
          {puedeCorregir && (
            <button
              type="button"
              className={styles.btnCorregir}
              onClick={() => setShowCorregirModal(true)}
              title="Crear una versión corregida del pedido (cancela el actual)"
            >
              <Edit3 size={14} />
              Corregir
            </button>
          )}
          <button
            type="button"
            className={styles.btnSecondary}
            onClick={() => onClose(false)}
          >
            Cerrar
          </button>
        </div>
      </div>

      {showVincularModal && pedido && (
        <ModalVincularFactura pedido={pedido} onClose={handleVincularClose} />
      )}
      {showVincularOCModal && pedido && (
        <ModalVincularOC
          pedido={pedido}
          onClose={() => setShowVincularOCModal(false)}
          onVinculada={handleVinculaOC}
        />
      )}
      {showCorregirModal && pedido && (
        <ModalCorregirPedido pedido={pedido} onClose={handleCorregirClose} />
      )}
    </div>
  );
}
