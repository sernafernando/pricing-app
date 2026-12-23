import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Plus,
  Eye,
  Pencil,
  Send,
  Check,
  X,
  Ban,
  Truck,
  ChevronLeft,
  ChevronRight,
  DollarSign,
  Clock,
  Trash2,
  Inbox,
  TrendingUp,
  RotateCcw,
  Landmark,
  Link2,
  FileText,
  ScanSearch,
} from 'lucide-react';
import api from '../../services/api';

// ponytail: this file is 1100+ lines and already violates the ~200-line
// component-size convention (list, filters, actions, cells, several modals).
// The genuine fix is a move-only split — bolting that onto this post-merge
// filter/query-lifecycle patch would bury the diff. Revisit next time this
// file is touched for an unrelated reason. Tracked in docs/tech-debt-ledger.md.
import { usePermisos } from '../../contexts/PermisosContext';
import { useDebounce } from '../../hooks/useDebounce';
import useComprasPedidos from '../../hooks/useComprasPedidos';
import { consumePedidoQuery, nextPedidoOpenNonce } from '../../hooks/useRecepcionDeposito';
import ModalPedidoCompra from './ModalPedidoCompra';
import ModalPedidoDetalle from './ModalPedidoDetalle';
import ModalConfirmarEliminacion from './ModalConfirmarEliminacion';
import SellInsPedido from './SellInsPedido';
import ProveedorComprasAutocomplete from './ProveedorComprasAutocomplete';
import SearchInput from '../SearchInput';
import DataTable from './_shared/DataTable';
import EstadoBadge from './_shared/EstadoBadge';
import { ejeProcesalLabel } from './_shared/ejeProcesalLabel';
import LoadingBlock from './_shared/LoadingBlock';
import FiltersBar from './_shared/FiltersBar';
import { equivalenteEnArs, formatMoneda } from './_shared/formatMoneda';
import styles from './TabPedidosCompra.module.css';

const PAGE_SIZE = 50;

const ESTADOS = [
  'borrador',
  'pendiente_aprobacion',
  'aprobado',
  'rechazado',
  'cancelado',
  'pagado_parcial',
  'pagado',
  'en_cuenta_corriente',
  'recibido',
  'con_faltantes',
  'controlado',
];

/** Sentinel in the Estado select — not a workflow `pedido.estado`. */
const FILTRO_PENDIENTE_VINCULO_ERP = 'pendiente_vinculo_erp';

const COLUMNS = [
  { key: 'numero', label: 'Número', width: '160px' },
  { key: 'empresa', label: 'Empresa', width: '104px' },
  { key: 'proveedor', label: 'Proveedor' },
  { key: 'moneda', label: 'Mon.', align: 'center', width: '60px' },
  { key: 'monto', label: 'Saldo', align: 'right', width: '180px' },
  { key: 'plazo', label: 'Plazo', width: '120px' },
  { key: 'fecha_pago', label: 'Fecha pago', width: '110px' },
  { key: 'estado', label: 'Estado', width: '168px' },
  { key: 'proceso', label: 'Proceso', width: '220px' },
  { key: 'acciones', label: '', align: 'right', width: '104px' },
];


const MATCH_STATUS_LABEL = {
  queued: 'Match en cola',
  running: 'Match en curso',
  done: 'Match listo',
  error: 'Match error',
  skipped: 'Match omitido',
};

const PROCESAL_TONE_CLASS = {
  recibido: 'procesalSuccess',
  controlado: 'procesalSuccess',
  faltantes_sin_res: 'procesalWarning',
  faltantes_con_res: 'procesalWarning',
  por_recibir: 'procesalInfo',
};

function procesalToneClass(pedido) {
  if (pedido.arribo_en_curso && pedido.eje_procesal === 'por_recibir') {
    return 'procesalEnCurso';
  }
  return PROCESAL_TONE_CLASS[pedido.eje_procesal] || '';
}

const renderPedidoChips = (p) => {
  const ocs = Array.isArray(p.ocs) ? p.ocs : [];
  const showOcChip = Boolean(p.oc_vinculada) || ocs.length > 0;
  const matchError = p.oc_match_status === 'error';
  return (
  <div className={styles.chipRow}>
    {showOcChip && (
      <span className={`${styles.chip} ${styles.chipInfo}`} data-testid="chip-oc" data-tone="info">
        <Link2 size={11} aria-hidden="true" />
        OC
      </span>
    )}
    {ocs.length > 1 &&
      ocs.map((oc) => (
        <span
          key={`${oc.oc_comp_id}-${oc.oc_bra_id}-${oc.oc_poh_id}`}
          className={styles.chipMuted}
          data-testid="oc-poh-label"
        >
          #{oc.oc_poh_id}
        </span>
      ))}
    {p.tiene_numero_factura && !p.factura_cargada && (
      <span className={styles.chipMuted} data-testid="chip-numero-factura" data-tone="muted">
        <FileText size={11} aria-hidden="true" />
        Número
      </span>
    )}
    {p.factura_cargada && (
      <span
        className={`${styles.chip} ${styles.chipSuccess}`}
        data-testid="chip-factura-cargada"
        data-tone="success"
      >
        <FileText size={11} aria-hidden="true" />
        Factura
      </span>
    )}
    {p.oc_match_status && (
      <span
        className={`${styles.chip} ${matchError ? styles.chipDanger : styles.chipWarning}`}
        data-testid={matchError ? 'chip-match-error' : 'chip-match'}
        data-tone={matchError ? 'danger' : 'warning'}
      >
        <ScanSearch size={11} aria-hidden="true" />
        {MATCH_STATUS_LABEL[p.oc_match_status] || p.oc_match_status}
      </span>
    )}
  </div>
  );
};

// Formateo consistente de fechas DATE (YYYY-MM-DD) al locale es-AR (dd/mm/yyyy).
const formatDate = (isoDate) => {
  if (!isoDate) return '—';
  try {
    // Tratamos la fecha como local para evitar el bug de off-by-one UTC.
    const [year, month, day] = String(isoDate).split('T')[0].split('-');
    if (!year || !month || !day) return isoDate;
    return `${day}/${month}/${year}`;
  } catch {
    return isoDate;
  }
};

export default function TabPedidosCompra() {
  const { tienePermiso } = usePermisos();
  const canManage = tienePermiso('administracion.gestionar_ordenes_compra');
  const canApprove = tienePermiso('administracion.aprobar_ordenes_compra');
  const canPay = tienePermiso('administracion.ejecutar_pagos');
  const canDeleteBasura = tienePermiso('administracion.eliminar_compras_basura');

  // Deep-link para "Pagar" (abre tab ordenes-pago con pedido pre-cargado)
  // and `?pedido=&focus=observaciones` from faltantes alerts.
  const [searchParams, setSearchParams] = useSearchParams();

  // Días hasta fecha para badges "vence en N días".
  const diasHasta = (isoDate) => {
    if (!isoDate) return null;
    try {
      const [y, m, d] = String(isoDate).split('T')[0].split('-');
      if (!y || !m || !d) return null;
      const target = new Date(Number(y), Number(m) - 1, Number(d));
      const hoy = new Date();
      hoy.setHours(0, 0, 0, 0);
      return Math.round((target - hoy) / (1000 * 60 * 60 * 24));
    } catch {
      return null;
    }
  };

  // Desestructurar funciones memoizadas para evitar loop en useEffect/useCallback.
  const {
    listar: listarPedidos,
    enviarAprobacion,
    aprobar: aprobarPedido,
    rechazar: rechazarPedido,
    reabrir: reabrirPedido,
    cancelar: cancelarPedido,
    generarEtiqueta,
    eliminar: eliminarPedido,
    marcarCuentaCorriente,
    revertirCuentaCorriente,
    loading: pedidosLoading,
    error: pedidosError,
  } = useComprasPedidos();

  // ── Cuenta corriente — estado propio para no pisar pedidosError global ──
  const [ccLoadingId, setCcLoadingId] = useState(null);
  const [ccError, setCcError] = useState(null);
  const [marcarCcModal, setMarcarCcModal] = useState(null); // pedido | null
  const [revertirCcModal, setRevertirCcModal] = useState(null); // pedido | null
  const [revertirCcMotivo, setRevertirCcMotivo] = useState('');
  const [revertirCcLoading, setRevertirCcLoading] = useState(false);
  const [revertirCcError, setRevertirCcError] = useState(null);

  // ── Hard-delete papelera state ──
  const [eliminarModal, setEliminarModal] = useState(null); // pedido | null
  const [eliminarLoading, setEliminarLoading] = useState(false);
  const [eliminarError, setEliminarError] = useState(null);

  // ── Data ──
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);

  // ── Filters ──
  const [filtroEstado, setFiltroEstado] = useState('');
  const [filtroEmpresa, setFiltroEmpresa] = useState('');
  const [filtroProveedorId, setFiltroProveedorId] = useState('');
  const [filtroDesde, setFiltroDesde] = useState('');
  const [filtroHasta, setFiltroHasta] = useState('');
  const [filtroDiferencial, setFiltroDiferencial] = useState(false);
  const [busqueda, setBusqueda] = useState('');
  const [qOc, setQOc] = useState('');
  const [qProducto, setQProducto] = useState('');
  const [qFactura, setQFactura] = useState('');
  const [filtroCreadoPorId, setFiltroCreadoPorId] = useState('');
  const debouncedBusqueda = useDebounce(busqueda, 300);
  const debouncedQOc = useDebounce(qOc, 300);
  const debouncedQProducto = useDebounce(qProducto, 300);
  const debouncedQFactura = useDebounce(qFactura, 300);

  const [empresas, setEmpresas] = useState([]);
  const [creadores, setCreadores] = useState([]);

  // ── Modals ──
  const [showModalForm, setShowModalForm] = useState(false);
  const [pedidoEditando, setPedidoEditando] = useState(null);
  const [showModalDetalle, setShowModalDetalle] = useState(false);
  const [pedidoDetalleId, setPedidoDetalleId] = useState(null);

  // ── Inline rechazar/cancelar motivo modal ──
  const [motivoModal, setMotivoModal] = useState(null); // { pedidoId, accion, titulo }
  const [motivoTexto, setMotivoTexto] = useState('');
  const [motivoAccionRechazo, setMotivoAccionRechazo] = useState('devolver_a_borrador');
  const [motivoLoading, setMotivoLoading] = useState(false);
  const [motivoError, setMotivoError] = useState(null);
  // The order's sell ins, shown before confirming: `items` null while loading or when they could not be read.
  const [motivoSellIns, setMotivoSellIns] = useState({ items: null, error: false });
  const momentoDelMotivo =
    motivoModal?.accion === 'rechazar' && motivoAccionRechazo === 'devolver_a_borrador' ? 'devolver' : 'anular';
  // ── Aprobar un pedido corregido que tiene sell in ──
  const [aprobarModal, setAprobarModal] = useState(null); // pedido | null
  const [aprobarLoading, setAprobarLoading] = useState(false);
  const [aprobarError, setAprobarError] = useState(null);
  const sellInsPedidos = useRef(0);

  // ── Fetch ──
  const fetchPedidos = useCallback(async () => {
    const params = { page, page_size: PAGE_SIZE };
    if (filtroEstado === FILTRO_PENDIENTE_VINCULO_ERP) {
      params.pendiente_vinculo_erp = true;
      params.excluir_estado = 'cancelado';
    } else if (filtroEstado) {
      params.estado = filtroEstado;
    } else {
      params.excluir_estado = 'cancelado';
    }
    if (filtroEmpresa) params.empresa_id = filtroEmpresa;
    if (filtroProveedorId) params.proveedor_id = filtroProveedorId;
    if (filtroDesde) params.desde = filtroDesde;
    if (filtroHasta) params.hasta = filtroHasta;
    if (filtroDiferencial) params.diferencial_cambio_pendiente = true;
    if (debouncedBusqueda.trim()) params.q_numero = debouncedBusqueda.trim();
    const oc = debouncedQOc.trim();
    if (oc) params.q_oc = oc;
    if (filtroCreadoPorId) params.creado_por_id = Number(filtroCreadoPorId);
    const prod = debouncedQProducto.trim();
    if (prod.length >= 2) params.q_producto = prod;
    const factura = debouncedQFactura.trim();
    if (factura) params.q_factura = factura;

    try {
      const data = await listarPedidos(params);
      setItems(data.items || []);
      setTotal(data.total || 0);
    } catch {
      setItems([]);
      setTotal(0);
    }
  }, [
    listarPedidos,
    page,
    filtroEstado,
    filtroEmpresa,
    filtroProveedorId,
    filtroDesde,
    filtroHasta,
    filtroDiferencial,
    debouncedBusqueda,
    debouncedQOc,
    debouncedQProducto,
    debouncedQFactura,
    filtroCreadoPorId,
  ]);

  const fetchEmpresas = useCallback(async () => {
    try {
      const { data } = await api.get('/admin/empresas');
      setEmpresas(data || []);
    } catch {
      setEmpresas([]);
    }
  }, []);

  const fetchCreadores = useCallback(async () => {
    try {
      const { data } = await api.get('/administracion/compras/usuarios-filtro-creado-por');
      setCreadores(Array.isArray(data) ? data : []);
    } catch {
      setCreadores([]);
    }
  }, []);

  useEffect(() => {
    fetchEmpresas();
    fetchCreadores();
  }, [fetchEmpresas, fetchCreadores]);

  useEffect(() => {
    fetchPedidos();
  }, [fetchPedidos]);

  useEffect(() => {
    const raw = searchParams.get('pedido');
    if (!raw) return;
    const id = Number(raw);
    if (!Number.isFinite(id) || id <= 0) return;
    setPedidoDetalleId(id);
    setShowModalDetalle(true);
    consumePedidoQuery(setSearchParams);
  }, [searchParams, setSearchParams]);

  // Reset page on filters
  useEffect(() => {
    setPage(1);
  }, [
    filtroEstado,
    filtroEmpresa,
    filtroProveedorId,
    filtroDesde,
    filtroHasta,
    filtroDiferencial,
    debouncedBusqueda,
    debouncedQOc,
    debouncedQProducto,
    debouncedQFactura,
    filtroCreadoPorId,
  ]);

  // ── Actions ──
  const handleOpenCrear = () => {
    setPedidoEditando(null);
    setShowModalForm(true);
  };

  const handleOpenEditar = (pedido) => {
    setPedidoEditando(pedido);
    setShowModalForm(true);
  };

  const handleCloseForm = (reload) => {
    setShowModalForm(false);
    setPedidoEditando(null);
    if (reload) fetchPedidos();
  };

  const handleOpenDetalle = (pedido) => {
    setPedidoDetalleId(pedido.id);
    setShowModalDetalle(true);
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('pedido', String(pedido.id));
        next.set('open', nextPedidoOpenNonce());
        return next;
      },
      { replace: true }
    );
  };

  const handleCloseDetalle = (result) => {
    // Firma backward-compatible:
    //   - false/undefined → cerrar sin recargar.
    //   - true           → cerrar + recargar.
    //   - objeto         → feature D: { reload, clonId?, pedidoId? }. Si
    //     viene un ID nuevo, reabrimos el detalle con ese pedido (nav
    //     bidireccional original↔clon).
    setShowModalDetalle(false);
    if (typeof result === 'object' && result !== null) {
      const { reload, clonId, pedidoId } = result;
      const next = clonId || pedidoId || null;
      if (next) {
        // Reabrir modal con el pedido relacionado (clon o original).
        setPedidoDetalleId(next);
        setShowModalDetalle(true);
        if (reload) fetchPedidos();
        return;
      }
      setPedidoDetalleId(null);
      consumePedidoQuery(setSearchParams);
      if (reload) fetchPedidos();
      return;
    }
    setPedidoDetalleId(null);
    consumePedidoQuery(setSearchParams);
    if (result) fetchPedidos();
  };

  const handleEnviarAprobacion = async (pedido) => {
    try {
      await enviarAprobacion(pedido.id);
      fetchPedidos();
    } catch {
      /* error ya queda en pedidosApi.error */
    }
  };

  const handleAprobar = async (pedido) => {
    setAprobarError(null);
    // Un pedido que se devolvió para corregir trae qué pasa con cada sell in: se lee antes de aprobar.
    const leido = await cargarSellIns(pedido.id);
    if (leido?.items.every((s) => !s.check)) {
      await confirmarAprobar(pedido, leido.version);
    } else {
      setAprobarModal(pedido);
    }
  };

  const confirmarAprobar = async (pedido, version) => {
    setAprobarLoading(true);
    setAprobarError(null);
    try {
      await aprobarPedido(pedido.id, null, version);
      setAprobarModal(null);
      fetchPedidos();
    } catch (err) {
      setAprobarError(err.response?.data?.detail || 'Error al aprobar el pedido.');
      if (err.response?.status === 409) {
        // Lo que pasa con su sell in cambió desde que se leyó (su factura, por ejemplo): se vuelve a leer.
        setAprobarModal(pedido);
        await cargarSellIns(pedido.id);
      } else {
        fetchPedidos(); // otra persona pudo haberlo aprobado antes: la lista muestra cómo quedó
      }
    } finally {
      setAprobarLoading(false);
    }
  };

  const cargarSellIns = async (pedidoId) => {
    sellInsPedidos.current += 1;
    const turno = sellInsPedidos.current;
    setMotivoSellIns({ items: null, error: false });
    try {
      const { data } = await api.get(`/administracion/compras/pedidos/${pedidoId}`);
      const leido = { items: data.sell_ins ?? [], version: data.sell_ins_read ?? null, error: false };
      if (turno === sellInsPedidos.current) setMotivoSellIns(leido);
      return leido;
    } catch {
      if (turno === sellInsPedidos.current) setMotivoSellIns({ items: null, error: true });
      return null;
    }
  };

  const renderSellIns = (pedidoId, momento) =>
    motivoSellIns.error ? (
      <div className={styles.errorBanner} role="alert">
        No se pudo leer el sell in del pedido.{' '}
        <button type="button" className={styles.btnSecondary} onClick={() => cargarSellIns(pedidoId)}>
          Reintentar
        </button>
      </div>
    ) : (
      <SellInsPedido sellIns={motivoSellIns.items ?? []} momento={momento} />
    );

  const openMotivoModal = (pedido, accion, titulo) => {
    cargarSellIns(pedido.id);
    setMotivoModal({ pedidoId: pedido.id, accion, titulo });
    setMotivoTexto('');
    setMotivoAccionRechazo('devolver_a_borrador');
    setMotivoError(null);
  };

  const handleSubmitMotivo = async () => {
    if (!motivoModal) return;
    const motivo = motivoTexto.trim();
    if (!motivo) {
      setMotivoError('El motivo es requerido.');
      return;
    }
    setMotivoLoading(true);
    setMotivoError(null);
    try {
      if (motivoModal.accion === 'rechazar') {
        await rechazarPedido(motivoModal.pedidoId, motivoAccionRechazo, motivo);
      } else if (motivoModal.accion === 'cancelar') {
        await cancelarPedido(motivoModal.pedidoId, motivo);
      }
      setMotivoModal(null);
      fetchPedidos();
    } catch (err) {
      setMotivoError(err.response?.data?.detail || 'Error al procesar la acción.');
    } finally {
      setMotivoLoading(false);
    }
  };

  const handleCancelarBorrador = async (pedido) => {
    // Cancelar desde borrador no requiere motivo obligatorio — usamos modal igual para UX.
    openMotivoModal(pedido, 'cancelar', 'Cancelar pedido');
  };

  const handleGenerarEtiqueta = async (pedido) => {
    try {
      await generarEtiqueta(pedido.id);
      fetchPedidos();
    } catch {
      /* noop */
    }
  };

  const handleReabrir = async (pedido) => {
    // Un pedido rechazado vuelve a borrador (editable). El backend soporta
    // ("rechazado","reabrir") → "borrador"; antes faltaba el botón y el pedido
    // quedaba trabado en rechazado sin poder editarse.
    try {
      await reabrirPedido(pedido.id);
      fetchPedidos();
    } catch {
      /* el hook expone el error en pedidosError */
    }
  };

  const handlePagarAhora = (pedido) => {
    // Deep-link al tab OPs con pedido pre-cargado (TabOrdenesPago lo lee).
    setSearchParams(
      {
        tab: 'ordenes-pago',
        accion: 'nueva-op',
        pedido_id: String(pedido.id),
      },
      { replace: false }
    );
  };

  const handleOpenMarcarCc = (pedido) => {
    setMarcarCcModal(pedido);
    setCcError(null);
  };

  const handleConfirmMarcarCc = async () => {
    if (!marcarCcModal) return;
    setCcLoadingId(marcarCcModal.id);
    setCcError(null);
    try {
      await marcarCuentaCorriente(marcarCcModal.id);
      setMarcarCcModal(null);
      fetchPedidos();
    } catch (err) {
      setCcError(err.response?.data?.detail || 'Error al marcar cuenta corriente.');
    } finally {
      setCcLoadingId(null);
    }
  };

  const handleOpenRevertirCc = (pedido) => {
    setRevertirCcModal(pedido);
    setRevertirCcMotivo('');
    setRevertirCcError(null);
  };

  const handleConfirmRevertirCc = async () => {
    if (!revertirCcModal) return;
    const motivo = revertirCcMotivo.trim();
    if (!motivo) {
      setRevertirCcError('El motivo es requerido.');
      return;
    }
    setRevertirCcLoading(true);
    setRevertirCcError(null);
    try {
      await revertirCuentaCorriente(revertirCcModal.id, motivo);
      setRevertirCcModal(null);
      fetchPedidos();
    } catch (err) {
      setRevertirCcError(
        err.response?.data?.detail || 'Error al revertir cuenta corriente.'
      );
    } finally {
      setRevertirCcLoading(false);
    }
  };

  const handleOpenEliminar = (pedido) => {
    cargarSellIns(pedido.id);
    setEliminarModal(pedido);
    setEliminarError(null);
  };

  const handleConfirmEliminar = async ({ motivo, challenge_palabra_usada }) => {
    if (!eliminarModal) return;
    setEliminarLoading(true);
    setEliminarError(null);
    try {
      await eliminarPedido(eliminarModal.id, motivo, challenge_palabra_usada);
      setEliminarModal(null);
      fetchPedidos();
    } catch (err) {
      setEliminarError(err.response?.data?.detail || 'Error al eliminar el pedido.');
    } finally {
      setEliminarLoading(false);
    }
  };

  // ── Render helpers ──
  const renderAcciones = (p) => {
    const estado = p.estado;
    const puedeEditar = canManage && estado === 'borrador';
    const puedeEnviar = canManage && estado === 'borrador';
    const puedeAprobar = canApprove && estado === 'pendiente_aprobacion';
    const puedeRechazar = canApprove && estado === 'pendiente_aprobacion';
    const puedeReabrir = canManage && estado === 'rechazado';
    const puedeCancelarBorrador =
      canManage && (estado === 'borrador' || estado === 'pendiente_aprobacion');
    const puedeCancelarAprobado = canManage && estado === 'aprobado';
    const puedeEtiqueta = canManage && estado === 'aprobado' && p.requiere_envio;
    const puedePagar = canPay && (estado === 'aprobado' || estado === 'pagado_parcial');
    const puedeEliminarBasura = canDeleteBasura && p.puede_eliminar === true;
    const puedeMarcarCuentaCorriente = canManage && estado === 'aprobado';
    const puedeRevertirCuentaCorriente = canManage && estado === 'en_cuenta_corriente';

    return (
      <div className={styles.rowActions} data-testid="row-actions">
        <button
          className={styles.iconBtn}
          onClick={() => handleOpenDetalle(p)}
          aria-label="Ver detalle"
          title="Ver detalle"
        >
          <Eye size={14} />
        </button>
        {puedeEditar && (
          <button
            className={styles.iconBtn}
            onClick={() => handleOpenEditar(p)}
            aria-label="Editar"
            title="Editar"
          >
            <Pencil size={14} />
          </button>
        )}
        {puedeEnviar && (
          <button
            className={styles.iconBtnPrimary}
            onClick={() => handleEnviarAprobacion(p)}
            aria-label="Enviar a aprobación"
            title="Enviar a aprobación"
          >
            <Send size={14} />
          </button>
        )}
        {puedeAprobar && (
          <button
            className={styles.iconBtnSuccess}
            onClick={() => handleAprobar(p)}
            aria-label="Aprobar"
            title="Aprobar"
          >
            <Check size={14} />
          </button>
        )}
        {puedeRechazar && (
          <button
            className={styles.iconBtnDanger}
            onClick={() => openMotivoModal(p, 'rechazar', 'Rechazar pedido')}
            aria-label="Rechazar"
            title="Rechazar"
          >
            <X size={14} />
          </button>
        )}
        {puedeReabrir && (
          <button
            className={styles.iconBtn}
            onClick={() => handleReabrir(p)}
            aria-label="Reabrir"
            title="Reabrir (vuelve a borrador)"
          >
            <RotateCcw size={14} />
          </button>
        )}
        {puedeCancelarBorrador && (
          <button
            className={styles.iconBtnDanger}
            onClick={() => handleCancelarBorrador(p)}
            aria-label="Cancelar"
            title="Cancelar"
          >
            <Ban size={14} />
          </button>
        )}
        {puedeCancelarAprobado && (
          <button
            className={styles.iconBtnDanger}
            onClick={() => openMotivoModal(p, 'cancelar', 'Cancelar pedido aprobado')}
            aria-label="Cancelar aprobado"
            title="Cancelar aprobado"
          >
            <Ban size={14} />
          </button>
        )}
        {puedeEtiqueta && (
          <button
            className={styles.iconBtnPrimary}
            onClick={() => handleGenerarEtiqueta(p)}
            aria-label="Generar etiqueta retiro"
            title="Generar etiqueta retiro"
          >
            <Truck size={14} />
          </button>
        )}
        {puedePagar && (
          <button
            className={styles.iconBtnSuccess}
            onClick={() => handlePagarAhora(p)}
            aria-label="Pagar"
            title="Crear OP imputada a este pedido"
          >
            <DollarSign size={14} />
          </button>
        )}
        {puedeMarcarCuentaCorriente && (
          <button
            className={styles.iconBtn}
            onClick={() => handleOpenMarcarCc(p)}
            disabled={ccLoadingId === p.id}
            aria-label="Cuenta corriente"
            title="Marcar como cuenta corriente (diferir pago)"
          >
            <Landmark size={14} />
          </button>
        )}
        {puedeRevertirCuentaCorriente && (
          <button
            className={styles.iconBtnDanger}
            onClick={() => handleOpenRevertirCc(p)}
            aria-label="Revertir cuenta corriente"
            title="Revertir cuenta corriente"
          >
            <RotateCcw size={14} />
          </button>
        )}
        {puedeEliminarBasura && (
          <button
            className={styles.iconBtnDanger}
            onClick={() => handleOpenEliminar(p)}
            aria-label="Eliminar definitivamente"
            title="Eliminar definitivamente (papelera)"
          >
            <Trash2 size={14} />
          </button>
        )}
      </div>
    );
  };

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const loading = pedidosLoading;

  // Renderea contenido de cada celda según la columna.
  const renderCell = (p, col) => {
    switch (col.key) {
      case 'numero':
        return <span className={styles.tdMono}>{p.numero}</span>;
      case 'empresa': {
        const nombre = p.empresa_nombre || `#${p.empresa_id}`;
        return (
          <span className={styles.empresaCell} data-testid="empresa-cell">
            {nombre}
          </span>
        );
      }
      case 'proveedor':
        return p.proveedor_nombre || `#${p.proveedor_id}`;
      case 'moneda':
        return <span className={styles.tdMono}>{p.moneda}</span>;
      case 'monto': {
        // REQ-FX-004 / REQ-FX-005: when FX differential is pending, replace the saldo
        // display with the ARS varianza amount and show the "Falta aplicar NC/ND" badge.
        if (p.varianza_tc_pendiente) {
          const varNeta = Number(p.varianza_tc_neta);
          return (
            <div className={styles.montoDual}>
              <span className={styles.montoArsPrincipal}>
                {formatMoneda(varNeta, 'ARS')}
                {' '}
                <span className={styles.monedaVarianzaLabel}>ARS</span>
              </span>
              <span className={styles.montoUsdSecundario}>diferencial a regularizar</span>
              <span className={styles.badgeDiferencial}>
                <TrendingUp size={11} />
                Falta aplicar NC/ND
              </span>
            </div>
          );
        }
        // Saldo pendiente (= monto - imputaciones efectivas) en moneda del
        // pedido. Si pedido es USD con TC, mostramos saldo ARS = saldo_usd × TC.
        // El total se muestra como subvalor para no perder contexto.
        const saldo = p.saldo_pendiente !== null && p.saldo_pendiente !== undefined
          ? Number(p.saldo_pendiente)
          : Number(p.monto);
        const equivSaldoArs = equivalenteEnArs(saldo, p.moneda, p.tipo_cambio);
        const equivTotalArs = equivalenteEnArs(p.monto, p.moneda, p.tipo_cambio);
        if (equivSaldoArs !== null) {
          return (
            <div className={styles.montoDual}>
              <span className={styles.montoArsPrincipal}>
                {formatMoneda(equivSaldoArs, 'ARS')}
              </span>
              <span className={styles.montoUsdSecundario}>
                {formatMoneda(saldo, 'USD')} pend.
                {equivTotalArs !== null && saldo !== Number(p.monto)
                  ? ` · total ${formatMoneda(equivTotalArs, 'ARS')}`
                  : ''}
              </span>
            </div>
          );
        }
        // ARS o sin TC: mostrar saldo directo
        if (saldo !== Number(p.monto)) {
          return (
            <div className={styles.montoDual}>
              <span className={styles.montoArsPrincipal}>{formatMoneda(saldo, p.moneda)}</span>
              <span className={styles.montoUsdSecundario}>
                pend. · total {formatMoneda(p.monto, p.moneda)}
              </span>
            </div>
          );
        }
        return formatMoneda(p.monto, p.moneda);
      }
      case 'plazo':
        return <span className={styles.tdSecondary}>{p.fecha_pago_texto || '—'}</span>;
      case 'fecha_pago': {
        const dias = diasHasta(p.fecha_pago_estimada);
        const mostrarBadgeVence = p.estado === 'aprobado' && dias !== null && dias <= 7;
        return (
          <span className={styles.fechaPagoCell}>
            <span className={styles.tdSecondary}>{formatDate(p.fecha_pago_estimada)}</span>
            {mostrarBadgeVence && (
              <span
                className={dias < 0 ? styles.badgeVencido : styles.badgeVenceUrgente}
              >
                <Clock size={11} />
                {dias < 0 ? `Vencido ${Math.abs(dias)}d` : dias === 0 ? 'Hoy' : `${dias}d`}
              </span>
            )}
          </span>
        );
      }
      case 'estado':
        return (
          <div className={styles.estadoCell} data-testid="estado-cell" data-layout="no-clip">
            <EstadoBadge
              variant="pedido"
              ejePago
              estado={p.estado}
              pagadoEn={p.pagado_en}
              saldo={p.saldo_pendiente}
            />
          </div>
        );
      case 'proceso':
        return (
          <div className={styles.procesoCell} data-testid="proceso-cell" data-layout="no-clip">
            {p.eje_procesal ? (
              <span
                className={`${styles.procesalBadge} ${styles[procesalToneClass(p)] || ''}`}
                data-testid="chip-eje-procesal"
              >
                {ejeProcesalLabel(
                  p.eje_procesal,
                  Boolean(p.requiere_envio),
                  Boolean(p.arribo_en_curso),
                )}
              </span>
            ) : (
              <span className={styles.tdSecondary}>—</span>
            )}
            {renderPedidoChips(p)}
          </div>
        );
      case 'acciones':
        return renderAcciones(p);
      default:
        return null;
    }
  };

  return (
    <div className={styles.container}>
      {/* Filters + primary action */}
      <FiltersBar
        actions={
          canManage && (
            <button className={styles.btnSuccess} onClick={handleOpenCrear}>
              <Plus size={14} /> Nuevo pedido
            </button>
          )
        }
      >
        <select
          className={styles.select}
          value={filtroEstado}
          onChange={(e) => setFiltroEstado(e.target.value)}
          aria-label="Filtrar por estado"
        >
          <option value="">Todos los estados</option>
          {ESTADOS.map((estado) => (
            <option key={estado} value={estado}>
              {estado}
            </option>
          ))}
          <option value={FILTRO_PENDIENTE_VINCULO_ERP}>Pendiente vínculo ERP</option>
        </select>
        <select
          className={styles.select}
          value={filtroEmpresa}
          onChange={(e) => setFiltroEmpresa(e.target.value)}
          aria-label="Filtrar por empresa"
        >
          <option value="">Todas las empresas</option>
          {empresas.map((emp) => (
            <option key={emp.id} value={emp.id}>
              {emp.nombre}
            </option>
          ))}
        </select>
        <div className={styles.filterProveedor}>
          <ProveedorComprasAutocomplete
            value={filtroProveedorId ? Number(filtroProveedorId) : null}
            onChange={(id) => setFiltroProveedorId(id ? String(id) : '')}
            placeholder="Proveedor..."
          />
        </div>
        <input
          type="date"
          className={styles.input}
          value={filtroDesde}
          onChange={(e) => setFiltroDesde(e.target.value)}
          title="Desde"
          aria-label="Desde"
        />
        <input
          type="date"
          className={styles.input}
          value={filtroHasta}
          onChange={(e) => setFiltroHasta(e.target.value)}
          title="Hasta"
          aria-label="Hasta"
        />
        <SearchInput
          value={busqueda}
          onChange={setBusqueda}
          placeholder="Nº pedido…"
          size="sm"
          className={styles.searchWrapper}
        />
        <SearchInput
          value={qOc}
          onChange={(v) => setQOc(v.replace(/\D/g, ''))}
          placeholder="Nº OC…"
          size="sm"
          className={styles.searchWrapper}
        />
        <SearchInput
          value={qProducto}
          onChange={setQProducto}
          placeholder="Producto / EAN en OC…"
          size="sm"
          className={styles.searchWrapper}
        />
        <SearchInput
          value={qFactura}
          onChange={setQFactura}
          placeholder="Nº factura…"
          size="sm"
          className={styles.searchWrapper}
        />
        <select
          className={styles.select}
          value={filtroCreadoPorId}
          onChange={(e) => setFiltroCreadoPorId(e.target.value)}
          aria-label="Filtrar por usuario que creó el pedido"
        >
          <option value="">Creado por (todos)</option>
          {creadores.map((u) => (
            <option key={u.id} value={u.id}>
              {u.nombre}
            </option>
          ))}
        </select>
        {/* REQ-FX-006: filter toggle for FX differential pending orders */}
        <label className={styles.filtroToggle}>
          <input
            type="checkbox"
            checked={filtroDiferencial}
            onChange={(e) => setFiltroDiferencial(e.target.checked)}
          />
          <TrendingUp size={13} />
          Solo con diferencial pendiente
        </label>
      </FiltersBar>

      {pedidosError && (
        <div className={styles.errorBanner}>{pedidosError}</div>
      )}

      {aprobarError && !aprobarModal && (
        <div className={styles.errorBanner} role="alert">{aprobarError}</div>
      )}
      {ccError && <div className={styles.errorBanner}>{ccError}</div>}

      {/* Table */}
      {loading && items.length === 0 ? (
        <LoadingBlock text="Cargando pedidos…" />
      ) : (
        <>
          <DataTable
            columns={COLUMNS}
            rows={items}
            renderCell={renderCell}
            empty={{
              icon: <Inbox size={28} strokeWidth={1.5} />,
              title: 'No hay pedidos con los filtros aplicados.',
            }}
            minWidth="1100px"
          />

          {totalPages > 1 && (
            <div className={styles.pagination}>
              <span>
                {total} pedidos — Página {page} de {totalPages}
              </span>
              <div className={styles.paginationBtns}>
                <button
                  className={styles.pageBtn}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  disabled={page === 1}
                  aria-label="Página anterior"
                >
                  <ChevronLeft size={14} />
                </button>
                <button
                  className={styles.pageBtn}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  disabled={page === totalPages}
                  aria-label="Página siguiente"
                >
                  <ChevronRight size={14} />
                </button>
              </div>
            </div>
          )}
        </>
      )}

      {/* Modals */}
      {showModalForm && (
        <ModalPedidoCompra
          pedido={pedidoEditando}
          empresas={empresas}
          onClose={handleCloseForm}
        />
      )}

      {showModalDetalle && pedidoDetalleId && (
        <ModalPedidoDetalle
          pedidoId={pedidoDetalleId}
          onClose={handleCloseDetalle}
        />
      )}

      {/* Inline motivo modal */}
      {motivoModal && (
        <div className={styles.modalOverlay}>
          <div className={styles.modalContent}>
            <div className={styles.modalHeader}>
              <span className={styles.modalTitle}>{motivoModal.titulo}</span>
              <button
                className={styles.modalCloseBtn}
                onClick={() => setMotivoModal(null)}
                aria-label="Cerrar"
              >
                <X size={18} />
              </button>
            </div>

            {motivoError && <div className={styles.errorBanner}>{motivoError}</div>}

            {renderSellIns(motivoModal.pedidoId, momentoDelMotivo)}

            {motivoModal.accion === 'rechazar' && (
              <div className={styles.formGroup}>
                <label className={styles.formLabel}>Acción</label>
                <select
                  className={styles.select}
                  value={motivoAccionRechazo}
                  onChange={(e) => setMotivoAccionRechazo(e.target.value)}
                >
                  <option value="devolver_a_borrador">Devolver a borrador</option>
                  <option value="cancelar_definitivo">Cancelar definitivamente</option>
                </select>
              </div>
            )}

            <div className={styles.formGroup}>
              <label className={styles.formLabel}>Motivo</label>
              <textarea
                className={styles.textarea}
                value={motivoTexto}
                onChange={(e) => setMotivoTexto(e.target.value)}
                placeholder="Describí el motivo..."
                rows={3}
              />
            </div>

            <div className={styles.formActions}>
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => setMotivoModal(null)}
                disabled={motivoLoading}
              >
                Cancelar
              </button>
              <button
                type="button"
                className={styles.btnDanger}
                onClick={handleSubmitMotivo}
                disabled={motivoLoading || motivoSellIns.items === null}
              >
                {motivoLoading ? 'Procesando...' : 'Confirmar'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Aprobar un pedido corregido: qué pasa con su sell in */}
      {aprobarModal && (
        <div className={styles.modalOverlay}>
          <div className={styles.modalContent} role="dialog" aria-modal="true" aria-label="Aprobar pedido corregido">
            <div className={styles.modalHeader}>
              <span className={styles.modalTitle}>Aprobar pedido {aprobarModal.numero}</span>
              <button className={styles.modalCloseBtn} onClick={() => setAprobarModal(null)} aria-label="Cerrar">
                <X size={18} />
              </button>
            </div>
            {aprobarError && <div className={styles.errorBanner}>{aprobarError}</div>}
            {renderSellIns(aprobarModal.id, 'aprobar')}
            <div className={styles.formActions}>
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => setAprobarModal(null)}
                disabled={aprobarLoading}
              >
                Cancelar
              </button>
              <button
                type="button"
                className={styles.btnSuccess}
                onClick={() => confirmarAprobar(aprobarModal, motivoSellIns.version)}
                disabled={aprobarLoading || motivoSellIns.items === null}
              >
                {aprobarLoading ? 'Aprobando...' : 'Aprobar pedido'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Marcar cuenta corriente modal */}
      {marcarCcModal && (
        <div className={styles.modalOverlay}>
          <div className={styles.modalContent}>
            <div className={styles.modalHeader}>
              <span className={styles.modalTitle}>
                Marcar cuenta corriente — #{marcarCcModal.numero}
              </span>
              <button
                className={styles.modalCloseBtn}
                onClick={() => setMarcarCcModal(null)}
                aria-label="Cerrar"
              >
                <X size={18} />
              </button>
            </div>

            {ccError && <div className={styles.errorBanner}>{ccError}</div>}

            <p className={styles.modalText}>
              Se creará una OP pendiente por el saldo total del pedido y el pago
              quedará diferido. El pedido pasará a depósito como cuenta corriente.
            </p>

            <div className={styles.formActions}>
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => setMarcarCcModal(null)}
                disabled={ccLoadingId === marcarCcModal.id}
              >
                Cancelar
              </button>
              <button
                type="button"
                className={styles.btnSuccess}
                onClick={handleConfirmMarcarCc}
                disabled={ccLoadingId === marcarCcModal.id}
              >
                {ccLoadingId === marcarCcModal.id ? 'Procesando...' : 'Confirmar'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Revertir cuenta corriente modal */}
      {revertirCcModal && (
        <div className={styles.modalOverlay}>
          <div className={styles.modalContent}>
            <div className={styles.modalHeader}>
              <span className={styles.modalTitle}>
                Revertir cuenta corriente — #{revertirCcModal.numero}
              </span>
              <button
                className={styles.modalCloseBtn}
                onClick={() => setRevertirCcModal(null)}
                aria-label="Cerrar"
              >
                <X size={18} />
              </button>
            </div>

            {revertirCcError && (
              <div className={styles.errorBanner}>{revertirCcError}</div>
            )}

            <div className={styles.formGroup}>
              <label className={styles.formLabel}>Motivo</label>
              <textarea
                className={styles.textarea}
                value={revertirCcMotivo}
                onChange={(e) => setRevertirCcMotivo(e.target.value)}
                placeholder="Describí el motivo de la reversión..."
                rows={3}
              />
            </div>

            <div className={styles.formActions}>
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => setRevertirCcModal(null)}
                disabled={revertirCcLoading}
              >
                Cancelar
              </button>
              <button
                type="button"
                className={styles.btnDanger}
                onClick={handleConfirmRevertirCc}
                disabled={revertirCcLoading}
              >
                {revertirCcLoading ? 'Procesando...' : 'Confirmar'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Hard-delete (papelera) modal */}
      <ModalConfirmarEliminacion
        open={!!eliminarModal}
        onClose={() => {
          setEliminarModal(null);
          setEliminarError(null);
        }}
        onConfirm={handleConfirmEliminar}
        titulo="Eliminar pedido definitivamente"
        entidadTipo="pedido"
        entidadNumero={eliminarModal?.numero || ''}
        sourceText={
          eliminarModal
            ? [eliminarModal.numero, eliminarModal.proveedor_nombre, eliminarModal.empresa_nombre]
            : ''
        }
        loading={eliminarLoading}
        error={eliminarError}
        bloqueado={motivoSellIns.items === null}
      >
        {eliminarModal && renderSellIns(eliminarModal.id, 'anular')}
      </ModalConfirmarEliminacion>
    </div>
  );
}
