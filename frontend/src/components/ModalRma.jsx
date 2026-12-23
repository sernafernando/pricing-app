import { useState, useEffect, useRef } from 'react';
import { usePermisos } from '../contexts/PermisosContext';
import { useDebounce } from '../hooks/useDebounce';
import api from '../services/api';
import ModalTesla, { ModalSection, ModalFooterButtons, ModalLoading } from './ModalTesla';
import ClaimCards from './ClaimCards';
import ProveedorAutocomplete from './ProveedorAutocomplete';
import { Search, Plus, Trash2, ExternalLink, Clock, User, PenLine, ShoppingCart, FileText, CalendarDays, Tag, Phone, Mail, Hash } from 'lucide-react';
import phone from '../styles/phone.module.css';
import styles from './ModalRma.module.css';

// Accumulates text locally, fires onCommit on blur to avoid per-keystroke API calls
function DeferredField({ value, onCommit, tag = 'input', disabled = false, ...props }) {
  const [local, setLocal] = useState(value ?? '');
  const committedRef = useRef(value ?? '');

  useEffect(() => {
    setLocal(value ?? '');
    committedRef.current = value ?? '';
  }, [value]);

  const handleBlur = () => {
    if (local !== committedRef.current) {
      committedRef.current = local;
      onCommit(local);
    }
  };

  const Element = tag === 'textarea' ? 'textarea' : 'input';
  return (
    <Element
      value={local}
      onChange={(e) => setLocal(e.target.value)}
      onBlur={handleBlur}
      disabled={disabled}
      {...props}
    />
  );
}


export default function ModalRma({ caso, onClose }) {
  const { tienePermiso } = usePermisos();
  const puedeGestionar = tienePermiso('rma.gestionar');
  const puedeEliminar = tienePermiso('rma.eliminar');
  const esNuevo = !caso;

  const [activeTab, setActiveTab] = useState('info');
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const [opciones, setOpciones] = useState({});
  const [casoData, setCasoData] = useState(caso || {});
  const [historial, setHistorial] = useState([]);

  // Búsqueda de traza para nuevo caso
  const [searchSerial, setSearchSerial] = useState('');
  const [trazaResult, setTrazaResult] = useState(null);
  const [buscandoTraza, setBuscandoTraza] = useState(false);

  // Búsqueda de producto por EAN/código/descripción
  const [searchProducto, setSearchProducto] = useState('');
  const [productoResults, setProductoResults] = useState([]);
  const [buscandoProducto, setBuscandoProducto] = useState(false);
  const debouncedSearchProducto = useDebounce(searchProducto, 400);
  const productoInputRef = useRef(null);

  // Item manual
  const [showManualForm, setShowManualForm] = useState(false);
  const [manualItem, setManualItem] = useState({ producto_desc: '', precio: '', ean: '', serial_number: '' });

  // Claims de ML para el tab "Reclamo ML"
  const [casoClaims, setCasoClaims] = useState([]);
  const [claimsLoading, setClaimsLoading] = useState(false);

  // Confirm dialog para eliminar caso (estilo TabEnviosFlex)
  const [confirmDialog, setConfirmDialog] = useState(null);
  const [confirmInput, setConfirmInput] = useState('');
  const [confirmComment, setConfirmComment] = useState('');
  const [eliminando, setEliminando] = useState(false);

  useEffect(() => {
    cargarOpciones();
    if (caso?.id) {
      cargarCasoCompleto();
      cargarHistorial();
    }
    // solo al montar — funciones de carga estables para este ciclo de vida del modal
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Cargar claims de ML cuando el caso tiene ml_id
  useEffect(() => {
    const mlId = casoData?.ml_id;
    if (!mlId) return;
    let cancelled = false;
    const fetchClaims = async () => {
      setClaimsLoading(true);
      try {
        const { data } = await api.get(`/seriales/traza/ml/${encodeURIComponent(mlId)}`);
        if (!cancelled) setCasoClaims(data.claims || []);
      } catch {
        if (!cancelled) setCasoClaims([]);
      } finally {
        if (!cancelled) setClaimsLoading(false);
      }
    };
    fetchClaims();
    return () => { cancelled = true; };
  }, [casoData?.ml_id]);

  useEffect(() => {
    if (!esNuevo) return;
    if (!debouncedSearchProducto || debouncedSearchProducto.length < 2) {
      setProductoResults([]);
      return;
    }
    let cancelled = false;
    const buscarProductos = async () => {
      setBuscandoProducto(true);
      try {
        // RMA's own search: it keeps the ERP cost the item price falls back to ('RMA tiene que ver los costos'),
        // which GET /productos blanks without productos.ver_costos.
        const { data } = await api.get('/rma-seguimiento/productos/buscar', {
          params: { search: debouncedSearchProducto, limite: 10 },
        });
        if (!cancelled) setProductoResults(data || []);
      } catch {
        if (!cancelled) setProductoResults([]);
      } finally {
        if (!cancelled) setBuscandoProducto(false);
      }
    };
    buscarProductos();
    return () => { cancelled = true; };
  }, [debouncedSearchProducto, esNuevo]);

  const cargarOpciones = async () => {
    try {
      const [opcionesRes, depositosRes] = await Promise.all([
        api.get('/rma-seguimiento/opciones', { params: { solo_activas: true } }),
        api.get('/rma-seguimiento/depositos'),
      ]);
      const grouped = {};
      for (const op of opcionesRes.data) {
        if (!grouped[op.categoria]) grouped[op.categoria] = [];
        grouped[op.categoria].push(op);
      }
      grouped.deposito_destino = depositosRes.data.map((d) => ({
        id: d.stor_id,
        valor: d.stor_desc,
      }));
      setOpciones(grouped);
    } catch {
      setLoadError('No se pudieron cargar las opciones de dropdowns.');
    }
  };

  const cargarCasoCompleto = async () => {
    setLoading(true);
    try {
      const { data } = await api.get(`/rma-seguimiento/${caso.id}`);
      setCasoData(data);
    } catch {
      setLoadError('Error al cargar el caso completo.');
    } finally {
      setLoading(false);
    }
  };

  const cargarHistorial = async () => {
    try {
      const { data } = await api.get(`/rma-seguimiento/${caso.id}/historial`);
      setHistorial(data);
    } catch {
      setHistorial([]);
    }
  };

  const buscarTraza = async () => {
    if (!searchSerial.trim()) return;
    setBuscandoTraza(true);
    setTrazaResult(null);
    try {
      const res = await api.get(`/seriales/traza/${searchSerial}`);
      setTrazaResult(res.data);
    } catch {
      try {
        const res = await api.get(`/seriales/traza/ml/${searchSerial}`);
        setTrazaResult(res.data);
      } catch {
        setTrazaResult({ error: 'No se encontraron resultados' });
      }
    } finally {
      setBuscandoTraza(false);
    }
  };

  const agregarItemDesdeTraza = (serial, articulo, pedido, movimientos = []) => {
    // Buscar movimiento tipo CLIENTE para obtener factura y precio
    const movCliente = movimientos?.find((m) => m.tipo === 'CLIENTE');
    // Buscar movimiento tipo PROVEEDOR para obtener datos del proveedor (compra)
    const movProveedor = movimientos?.find((m) => m.tipo === 'PROVEEDOR');

    const nuevoItem = {
      serial_number: serial || null,
      item_id: articulo?.item_id || null,
      ean: articulo?.codigo || null,
      producto_desc: articulo?.descripcion || 'Sin descripción',
      precio: null,
      link_ml: pedido?.ml_id ? `https://www.mercadolibre.com.ar/ventas/${pedido.ml_id}/detalle` : null,
      // Datos extra de la operación para referencia
      is_id: movCliente?.is_id || null,
      it_transaction: movCliente?.ct_transaction || null,
      // Auto-completar proveedor desde la traza de compra
      proveedor_nombre: movProveedor?.referencia_nombre || null,
      supp_id: movProveedor?.referencia_id || null,
    };

    // Determinar origen basado en si hay ML ID
    const origenDetectado = pedido?.ml_id ? 'mercadolibre' : null;

    // Extraer teléfono como número (el campo cliente_numero es int en el backend)
    const telRaw = pedido?.cliente_telefono?.replace(/\D/g, '');
    const telNumero = telRaw ? Number(telRaw) : null;

    setCasoData((prev) => ({
      ...prev,
      items: [...(prev.items || []), nuevoItem],
      ml_id: prev.ml_id || pedido?.ml_id || null,
      cliente_nombre: prev.cliente_nombre || pedido?.cliente || null,
      cliente_dni: prev.cliente_dni || pedido?.cliente_dni || null,
      cliente_numero: prev.cliente_numero || telNumero,
      cust_id: prev.cust_id || pedido?.cust_id || null,
      origen: prev.origen || origenDetectado,
    }));
  };

  const agregarItemDesdeProducto = (producto) => {
    const nuevoItem = {
      serial_number: null,
      item_id: producto.item_id || null,
      ean: producto.codigo || null,
      producto_desc: producto.descripcion || 'Sin descripción',
      precio: producto.precio_lista_ml || producto.costo || null,
      link_ml: null,
    };

    setCasoData((prev) => ({
      ...prev,
      items: [...(prev.items || []), nuevoItem],
    }));
    setSearchProducto('');
    setProductoResults([]);
  };

  const agregarItemManual = () => {
    if (!manualItem.producto_desc.trim()) return;
    const nuevoItem = {
      serial_number: manualItem.serial_number || null,
      item_id: null,
      ean: manualItem.ean || null,
      producto_desc: manualItem.producto_desc.trim(),
      precio: manualItem.precio ? Number(manualItem.precio) : null,
      link_ml: null,
    };
    setCasoData((prev) => ({
      ...prev,
      items: [...(prev.items || []), nuevoItem],
    }));
    setManualItem({ producto_desc: '', precio: '', ean: '', serial_number: '' });
    setShowManualForm(false);
  };

  const [guardarError, setGuardarError] = useState(null);
  const guardandoRef = useRef(false);

  const handleGuardar = async () => {
    // Guardia inmediata contra doble-click (ref es síncrono, no espera re-render)
    if (guardandoRef.current) return;
    guardandoRef.current = true;

    setGuardarError(null);

    // Validación: caso nuevo necesita al menos 1 item
    if (esNuevo && (!casoData.items || casoData.items.length === 0)) {
      setGuardarError('Agregá al menos un artículo antes de guardar el caso.');
      guardandoRef.current = false;
      return;
    }

    if (esNuevo) {
      // Background save: cerramos el modal inmediatamente y la request sigue en segundo plano.
      // El padre recibe la promesa para actualizar el listado cuando termine.
      const savePromise = api.post('/rma-seguimiento', {
        cust_id: casoData.cust_id,
        cliente_nombre: casoData.cliente_nombre,
        cliente_dni: casoData.cliente_dni,
        cliente_numero: casoData.cliente_numero,
        ml_id: casoData.ml_id,
        origen: casoData.origen,
        items: (casoData.items || []).map((i) => ({
          serial_number: i.serial_number,
          item_id: i.item_id,
          is_id: i.is_id,
          it_transaction: i.it_transaction,
          ean: i.ean,
          producto_desc: i.producto_desc,
          precio: i.precio,
          estado_facturacion: i.estado_facturacion,
          link_ml: i.link_ml,
          supp_id: i.supp_id,
          proveedor_nombre: i.proveedor_nombre,
        })),
      });
      guardandoRef.current = false;
      onClose({ backgroundSave: savePromise });
      return;
    }

    // Caso existente: guardado síncrono (es rápido, solo actualiza campos a nivel caso)
    setGuardando(true);
    try {
      await api.put(`/rma-seguimiento/${caso.id}`, {
        cust_id: casoData.cust_id,
        cliente_nombre: casoData.cliente_nombre,
        cliente_dni: casoData.cliente_dni,
        cliente_numero: casoData.cliente_numero,
        ml_id: casoData.ml_id,
        origen: casoData.origen,
        estado_caso_id: casoData.estado_caso_id,
        marcado_borrar_pedido: casoData.marcado_borrar_pedido,
        estado_reclamo_ml_id: casoData.estado_reclamo_ml_id,
        cobertura_ml_id: casoData.cobertura_ml_id,
        monto_cubierto: casoData.monto_cubierto,
        observaciones: casoData.observaciones,
        corroborar_nc: casoData.corroborar_nc,
      });
      onClose(true);
    } catch {
      setGuardarError('Error al guardar el caso. Intentá de nuevo.');
    } finally {
      setGuardando(false);
      guardandoRef.current = false;
    }
  };

  // ── Confirm dialog (estilo TabEnviosFlex) ────────────────────
  const pedirConfirmacion = (title, message, { challengeWord = null, showComment = false } = {}) =>
    new Promise((resolve) => {
      setConfirmInput('');
      setConfirmComment('');
      setConfirmDialog({
        title,
        message,
        challengeWord,
        showComment,
        onConfirm: (comment) => {
          setConfirmDialog(null);
          setConfirmInput('');
          setConfirmComment('');
          resolve({ confirmed: true, comment });
        },
        onCancel: () => {
          setConfirmDialog(null);
          setConfirmInput('');
          setConfirmComment('');
          resolve({ confirmed: false, comment: null });
        },
      });
    });

  const handleEliminar = async () => {
    const { confirmed, comment } = await pedirConfirmacion(
      'Eliminar caso RMA',
      `¿Eliminar el caso ${casoData.numero_caso || '#' + caso.id}? El caso quedará inactivo y no se mostrará en el listado.`,
      { challengeWord: casoData.numero_caso || null, showComment: true },
    );
    if (!confirmed) return;

    setEliminando(true);
    try {
      await api.delete(`/rma-seguimiento/${caso.id}`, {
        data: { motivo: comment },
      });
      onClose(true);
    } catch {
      setGuardarError('Error al eliminar el caso.');
    } finally {
      setEliminando(false);
    }
  };

  const [itemError, setItemError] = useState(null);

  const handleItemUpdate = async (itemId, field, value) => {
    if (!caso?.id) return;
    setItemError(null);
    try {
      const payload = typeof field === 'object' ? field : { [field]: value };
      const { data } = await api.put(`/rma-seguimiento/${caso.id}/items/${itemId}`, payload);
      setCasoData((prev) => ({
        ...prev,
        items: prev.items.map((i) => (i.id === itemId ? data : i)),
      }));
    } catch {
      setItemError(`Error al actualizar item #${itemId}.`);
    }
  };

  const renderDropdown = (categoria, value, onChange, disabled = false) => {
    const opts = opciones[categoria] || [];
    return (
      <select value={value || ''} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)} disabled={disabled} className={styles.select}>
        <option value="">— Seleccionar —</option>
        {opts.map((op) => (
          <option key={op.id} value={op.id}>{op.valor}</option>
        ))}
      </select>
    );
  };

  const renderItemMeta = (item, tipoUsuario, tipoFecha) => {
    const userId = item[tipoUsuario];
    const fecha = item[tipoFecha];
    if (!fecha) return null;
    return (
      <div className={styles.meta}>
        <User size={12} /> Usuario #{userId} <Clock size={12} /> {new Date(fecha).toLocaleString('es-AR', { hour12: false })}
      </div>
    );
  };

  const tabs = [
    { id: 'info', label: 'Información' },
    ...(esNuevo ? [] : [
      { id: 'recepcion', label: 'Recepción' },
      { id: 'revision', label: 'Revisión' },
      { id: 'reclamo', label: 'Reclamo ML' },
      { id: 'proveedor', label: 'Proveedor' },
      { id: 'proceso', label: 'Proceso' },
      { id: 'historial', label: 'Historial', badge: historial.length || undefined },
    ]),
  ];

  return (
    <>
    <ModalTesla
      isOpen={true}
      onClose={() => onClose(false)}
      closeOnOverlay={false}
      title={esNuevo ? 'Nuevo Caso RMA' : `Caso ${casoData.numero_caso || ''}`}
      subtitle={casoData.cliente_nombre || 'Sin cliente'}
      size="xl"
      className={`${phone.fields} ${phone.screen}`}
      tabs={tabs}
      activeTab={activeTab}
      onTabChange={setActiveTab}
      footer={
         puedeGestionar && (
          <div className={styles.footerRow}>
            {!esNuevo && puedeEliminar && (
              <button
                className="btn-tesla outline-subtle-danger sm"
                onClick={handleEliminar}
                disabled={eliminando}
              >
                <Trash2 size={14} /> {eliminando ? 'Eliminando...' : 'Eliminar caso'}
              </button>
            )}
            {(guardarError || itemError) && <span className={styles.footerError}>{guardarError || itemError}</span>}
            <ModalFooterButtons
              onCancel={() => onClose(false)}
              onConfirm={handleGuardar}
              confirmText={esNuevo ? 'Crear Caso' : 'Guardar'}
              confirmLoading={guardando}
            />
          </div>
        )
      }
    >
      {loadError && <p className={styles.loadError}>{loadError}</p>}
      {loading ? <ModalLoading message="Cargando caso..." /> : (
        <>
          {/* ═══════════ TAB: Información ═══════════ */}
          {activeTab === 'info' && (
            <div>
              {/* Búsqueda de traza (solo nuevo) */}
              {esNuevo && (
                <ModalSection title="Buscar artículo por serie o ML ID">
                  <div className={styles.searchRow}>
                    <div className={styles.searchInputWrapper}>
                      <input
                        type="text"
                        placeholder="Ingresar serie o ID de venta ML..."
                        value={searchSerial}
                        onChange={(e) => setSearchSerial(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && buscarTraza()}
                        className={styles.input}
                      />
                      <button className="btn-tesla outline-subtle-primary sm" onClick={buscarTraza} disabled={buscandoTraza}>
                        <Search size={14} /> {buscandoTraza ? 'Buscando...' : 'Buscar'}
                      </button>
                    </div>
                  </div>

                  {trazaResult && !trazaResult.error && (
                    <div className={styles.trazaResults}>
                      <p className={styles.trazaResultsLabel}>Resultados de traza:</p>

                      {/* Datos de la operación (pedidos asociados) */}
                      {(trazaResult.pedidos || []).length > 0 && (
                        <div className={styles.trazaOperacion}>
                          {trazaResult.pedidos.map((pedido) => (
                            <div key={`${pedido.soh_id}-${pedido.ml_id}`} className={styles.trazaOperacionCard}>
                              <div className={styles.trazaOperacionHeader}>
                                <ShoppingCart size={14} />
                                {pedido.ml_id ? (
                                  <a
                                    href={`https://www.mercadolibre.com.ar/ventas/${pedido.ml_id}/detalle`}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className={styles.trazaOperacionLink}
                                  >
                                    Venta ML #{pedido.ml_id} <ExternalLink size={12} />
                                  </a>
                                ) : (
                                  <span className={styles.trazaOperacionTitle}>Pedido #{pedido.soh_id}</span>
                                )}
                                {pedido.estado && (
                                  <span className={styles.trazaOperacionBadge}>{pedido.estado}</span>
                                )}
                              </div>
                              <div className={styles.trazaOperacionDetails}>
                                {pedido.cust_id > 0 && (
                                  <div className={styles.trazaOperacionDetail}>
                                    <Hash size={12} />
                                    <span>Cliente #{pedido.cust_id}</span>
                                  </div>
                                )}
                                {pedido.cliente && (
                                  <div className={styles.trazaOperacionDetail}>
                                    <User size={12} />
                                    <span>{pedido.cliente}</span>
                                  </div>
                                )}
                                {pedido.soh_id > 0 && pedido.ml_id && (
                                  <div className={styles.trazaOperacionDetail}>
                                    <ShoppingCart size={12} />
                                    <span>Pedido #{pedido.soh_id}</span>
                                  </div>
                                )}
                                {pedido.fecha && (
                                  <div className={styles.trazaOperacionDetail}>
                                    <CalendarDays size={12} />
                                    <span>{new Date(pedido.fecha).toLocaleDateString('es-AR')}</span>
                                  </div>
                                )}
                                {pedido.shipping_id && (
                                  <div className={styles.trazaOperacionDetail}>
                                    <Tag size={12} />
                                    <span>Envío #{pedido.shipping_id}</span>
                                  </div>
                                )}
                                {pedido.cliente_dni && (
                                  <div className={styles.trazaOperacionDetail}>
                                    <FileText size={12} />
                                    <span>{pedido.cliente_dni}</span>
                                  </div>
                                )}
                                {pedido.cliente_telefono && (
                                  <div className={styles.trazaOperacionDetail}>
                                    <Phone size={12} />
                                    <span>{pedido.cliente_telefono}</span>
                                  </div>
                                )}
                                {pedido.cliente_email && (
                                  <div className={styles.trazaOperacionDetail}>
                                    <Mail size={12} />
                                    <span>{pedido.cliente_email}</span>
                                  </div>
                                )}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}

                      {/* Factura/documento de venta (del movimiento tipo CLIENTE) */}
                      {(trazaResult.movimientos || []).some((m) => m.tipo === 'CLIENTE') && (
                        <div className={styles.trazaFactura}>
                          {trazaResult.movimientos
                            .filter((m) => m.tipo === 'CLIENTE')
                            .map((mov) => (
                              <div key={mov.is_id} className={styles.trazaFacturaItem}>
                                <FileText size={12} />
                                <span>{mov.nro_documento || 'Sin documento'}</span>
                                {mov.fecha_documento && (
                                  <span className={styles.trazaFacturaFecha}>
                                    {new Date(mov.fecha_documento).toLocaleDateString('es-AR')}
                                  </span>
                                )}
                                {mov.dias_a_la_fecha != null && (
                                  <span className={styles.trazaFacturaDias}>
                                    hace {mov.dias_a_la_fecha} días
                                  </span>
                                )}
                              </div>
                            ))}
                        </div>
                      )}

                      {/* Claims de MercadoLibre asociados */}
                      <ClaimCards claims={trazaResult.claims} />

                      {/* Artículo encontrado (búsqueda por serial) */}
                      {trazaResult.articulo && (
                        <div className={styles.trazaItem}>
                          <div>
                            <div className={styles.trazaItemDesc}>{trazaResult.articulo.descripcion}</div>
                            <div className={styles.trazaItemMeta}>
                              {trazaResult.serial} — {trazaResult.articulo.codigo}
                            </div>
                          </div>
                          <button className="btn-tesla outline-subtle-success sm" onClick={() => agregarItemDesdeTraza(trazaResult.serial, trazaResult.articulo, trazaResult.pedidos?.[0], trazaResult.movimientos)}>
                            <Plus size={14} /> Agregar
                          </button>
                        </div>
                      )}

                      {/* Seriales encontrados (búsqueda por ML ID) */}
                      {trazaResult.seriales?.map((s, idx) => (
                        <div key={idx} className={styles.trazaItem}>
                          <div>
                            <div className={styles.trazaItemDesc}>{s.articulo?.descripcion || 'Sin descripción'}</div>
                            <div className={styles.trazaItemMeta}>
                              {s.serial ||
                                [s.articulo?.codigo, s.cantidad != null && `Cant. ${s.cantidad}`]
                                  .filter(Boolean)
                                  .join(' · ')}
                            </div>
                          </div>
                          <button className="btn-tesla outline-subtle-success sm" onClick={() => agregarItemDesdeTraza(s.serial, s.articulo, trazaResult.pedidos?.[0], s.movimientos)}>
                            <Plus size={14} /> Agregar
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                  {trazaResult?.error && (
                    <p className={styles.trazaError}>{trazaResult.error}</p>
                  )}
                </ModalSection>
              )}

              {/* Buscar por EAN / código / descripción (solo nuevo) */}
              {esNuevo && (
                <ModalSection title="Buscar producto por EAN / código / descripción">
                  <div className={styles.productoSearchContainer}>
                    <div className={styles.productoSearchRow}>
                      <div className={styles.productoInputWrapper}>
                        <input
                          ref={productoInputRef}
                          type="text"
                          placeholder="Escribí un EAN, código o parte de la descripción..."
                          value={searchProducto}
                          onChange={(e) => setSearchProducto(e.target.value)}
                          className={`${styles.input} ${styles.productoInputWithIcon}`}
                        />
                        <Search size={14} className={styles.productoSearchIcon} />
                      </div>
                      <button
                        className="btn-tesla ghost sm"
                        onClick={() => setShowManualForm(!showManualForm)}
                        title="Agregar artículo manual"
                        aria-label="Agregar artículo manual"
                      >
                        <PenLine size={14} /> Manual
                      </button>
                    </div>

                    {buscandoProducto && (
                      <p className={styles.searchHint}>Buscando...</p>
                    )}

                    {productoResults.length > 0 && (
                      <div className={styles.productoResults}>
                        {productoResults.map((p) => (
                          <div
                            key={p.item_id}
                            className={styles.productoResultItem}
                            onClick={() => agregarItemDesdeProducto(p)}
                          >
                            <div className={styles.productoResultInfo}>
                              <div className={styles.productoResultDesc}>
                                {p.descripcion}
                              </div>
                              <div className={styles.productoResultMeta}>
                                <span>{p.codigo}</span>
                                {p.marca && <span>{p.marca}</span>}
                                {p.stock > 0 && <span className={styles.productoResultStock}>Stock: {p.stock}</span>}
                                {p.stock === 0 && <span className={styles.productoResultNoStock}>Sin stock</span>}
                              </div>
                            </div>
                            {p.precio_lista_ml && (
                              <span className={styles.productoResultPrice}>
                                ${Number(p.precio_lista_ml).toLocaleString('es-AR')}
                              </span>
                            )}
                            <Plus size={16} className={styles.productoResultAdd} />
                          </div>
                        ))}
                      </div>
                    )}

                    {!buscandoProducto && searchProducto.length >= 2 && productoResults.length === 0 && debouncedSearchProducto === searchProducto && (
                      <p className={styles.noResults}>
                        No se encontraron productos. Podés agregarlo manualmente.
                      </p>
                    )}
                  </div>

                  {/* Formulario de item manual */}
                  {showManualForm && (
                    <div className={styles.manualForm}>
                      <p className={styles.manualFormLabel}>
                        Agregar artículo que no está en el sistema:
                      </p>
                      <div className={styles.manualFormGrid}>
                        <input
                          className={styles.input}
                          placeholder="Descripción del producto *"
                          value={manualItem.producto_desc}
                          onChange={(e) => setManualItem({ ...manualItem, producto_desc: e.target.value })}
                          onKeyDown={(e) => e.key === 'Enter' && agregarItemManual()}
                        />
                        <input
                          className={styles.input}
                          type="number"
                          step="0.01"
                          placeholder="Precio"
                          value={manualItem.precio}
                          onChange={(e) => setManualItem({ ...manualItem, precio: e.target.value })}
                          onKeyDown={(e) => e.key === 'Enter' && agregarItemManual()}
                        />
                        <input
                          className={styles.input}
                          placeholder="EAN / Código"
                          value={manualItem.ean}
                          onChange={(e) => setManualItem({ ...manualItem, ean: e.target.value })}
                          onKeyDown={(e) => e.key === 'Enter' && agregarItemManual()}
                        />
                        <input
                          className={styles.input}
                          placeholder="Nro. Serie (opcional)"
                          value={manualItem.serial_number}
                          onChange={(e) => setManualItem({ ...manualItem, serial_number: e.target.value })}
                          onKeyDown={(e) => e.key === 'Enter' && agregarItemManual()}
                        />
                      </div>
                      <div className={styles.manualFormActions}>
                        <button className="btn-tesla ghost sm" onClick={() => setShowManualForm(false)}>
                          Cancelar
                        </button>
                        <button
                          className="btn-tesla outline-subtle-success sm"
                          onClick={agregarItemManual}
                          disabled={!manualItem.producto_desc.trim()}
                        >
                          <Plus size={14} /> Agregar
                        </button>
                      </div>
                    </div>
                  )}
                </ModalSection>
              )}

              {/* Datos del caso */}
              <ModalSection title="Datos del caso">
                <div className={styles.grid3}>
                  <label>
                    <span className={styles.label}>Cliente</span>
                    <input className={styles.input} value={casoData.cliente_nombre || ''} onChange={(e) => setCasoData({ ...casoData, cliente_nombre: e.target.value })} disabled={!puedeGestionar} />
                  </label>
                  <label>
                    <span className={styles.label}>DNI / CUIT</span>
                    <input className={styles.input} value={casoData.cliente_dni || ''} onChange={(e) => setCasoData({ ...casoData, cliente_dni: e.target.value })} disabled={!puedeGestionar} />
                  </label>
                  <label>
                    <span className={styles.label}>N° Cliente (ERP)</span>
                    <input className={styles.input} type="number" value={casoData.cust_id || ''} onChange={(e) => setCasoData({ ...casoData, cust_id: e.target.value ? Number(e.target.value) : null })} disabled={!puedeGestionar} placeholder="ID del cliente en ERP" />
                  </label>
                  <label>
                    <span className={styles.label}>Teléfono de contacto</span>
                    <input className={styles.input} type="tel" value={casoData.cliente_numero || ''} onChange={(e) => setCasoData({ ...casoData, cliente_numero: e.target.value ? Number(e.target.value.replace(/\D/g, '')) : null })} disabled={!puedeGestionar} placeholder="Ej: 1155443322" />
                  </label>
                  <label>
                    <span className={styles.label}>ML ID</span>
                    <input className={styles.input} value={casoData.ml_id || ''} onChange={(e) => setCasoData({ ...casoData, ml_id: e.target.value })} disabled={!puedeGestionar} />
                  </label>
                  <label>
                    <span className={styles.label}>Origen</span>
                    <select className={styles.select} value={casoData.origen || ''} onChange={(e) => setCasoData({ ...casoData, origen: e.target.value })} disabled={!puedeGestionar}>
                      <option value="">— Seleccionar —</option>
                      <option value="mercadolibre">MercadoLibre</option>
                      <option value="tienda_nube">Tienda Nube</option>
                      <option value="mostrador">Mostrador</option>
                    </select>
                  </label>
                </div>
              </ModalSection>

              {/* Items */}
              <ModalSection title={`Artículos (${(casoData.items || []).length})`}>
                {(casoData.items || []).length === 0 ? (
                  <p className={styles.emptyItems}>No hay artículos. Usá la búsqueda de traza para agregar.</p>
                ) : (
                  <div className={styles.itemsList}>
                    {(casoData.items || []).map((item, idx) => (
                      <div key={item.id || idx} className={styles.itemCard}>
                        <div className={styles.itemInfo}>
                          <div className={styles.itemDesc}>{item.producto_desc || '—'}</div>
                          <div className={styles.itemMeta}>
                            {item.serial_number && <span>S/N: {item.serial_number}</span>}
                            {item.precio && <span>${Number(item.precio).toLocaleString('es-AR')}</span>}
                            {item.estado_facturacion && <span>{item.estado_facturacion}</span>}
                          </div>
                        </div>
                        {item.link_ml && (
                          <a href={item.link_ml} target="_blank" rel="noopener noreferrer" className="btn-tesla ghost sm" title="Ver en ML">
                            <ExternalLink size={14} />
                          </a>
                        )}
                        {esNuevo && (
                          <button className="btn-tesla ghost sm" onClick={() => setCasoData((prev) => ({ ...prev, items: prev.items.filter((_, i) => i !== idx) }))} title="Quitar" aria-label="Quitar artículo">
                            <Trash2 size={14} />
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </ModalSection>

              {/* Campos caso-level (solo edición) */}
              {!esNuevo && (
                <>
                  <ModalSection title="Observaciones">
                    <textarea
                      className={styles.textarea}
                      rows={3}
                      value={casoData.observaciones || ''}
                      onChange={(e) => setCasoData({ ...casoData, observaciones: e.target.value })}
                      placeholder="Observaciones generales del caso..."
                      disabled={!puedeGestionar}
                    />
                  </ModalSection>

                  <ModalSection title="Auditoría">
                    <div className={styles.grid2}>
                      <label>
                        <span className={styles.label}>Corroborar NC</span>
                        <input className={styles.input} value={casoData.corroborar_nc || ''} onChange={(e) => setCasoData({ ...casoData, corroborar_nc: e.target.value })} disabled={!puedeGestionar} />
                      </label>
                      <div>
                        <span className={styles.label}>Fecha</span>
                        <span className={styles.itemDesc}>{casoData.fecha_caso || '—'}</span>
                      </div>
                    </div>
                  </ModalSection>
                </>
              )}
            </div>
          )}

          {/* ═══════════ TAB: Recepción ═══════════ */}
          {activeTab === 'recepcion' && (
            <div>
              {(casoData.items || []).map((item) => (
                <ModalSection key={item.id} title={item.producto_desc || `Item #${item.id}`}>
                  <div className={styles.grid3}>
                    <label>
                      <span className={styles.label}>Estado de recepción</span>
                      {renderDropdown('estado_recepcion', item.estado_recepcion_id, (v) => handleItemUpdate(item.id, 'estado_recepcion_id', v), !puedeGestionar)}
                    </label>
                    <label>
                      <span className={styles.label}>Costo de envío</span>
                      <DeferredField className={styles.input} type="number" step="0.01" value={item.costo_envio ?? ''} onCommit={(v) => handleItemUpdate(item.id, 'costo_envio', v ? Number(v) : null)} disabled={!puedeGestionar} />
                    </label>
                    <label>
                      <span className={styles.label}>Causa de devolución</span>
                      {renderDropdown('causa_devolucion', item.causa_devolucion_id, (v) => handleItemUpdate(item.id, 'causa_devolucion_id', v), !puedeGestionar)}
                    </label>
                  </div>
                  {renderItemMeta(item, 'recepcion_usuario_id', 'recepcion_fecha')}
                </ModalSection>
              ))}
            </div>
          )}

          {/* ═══════════ TAB: Revisión ═══════════ */}
          {activeTab === 'revision' && (
            <div>
              {(casoData.items || []).map((item) => (
                <ModalSection key={item.id} title={item.producto_desc || `Item #${item.id}`}>
                  <div className={styles.grid3}>
                    <label>
                      <span className={styles.label}>Apto para la venta</span>
                      {renderDropdown('apto_venta', item.apto_venta_id, (v) => handleItemUpdate(item.id, 'apto_venta_id', v), !puedeGestionar)}
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.requirio_reacondicionamiento || false} onChange={(e) => handleItemUpdate(item.id, 'requirio_reacondicionamiento', e.target.checked)} disabled={!puedeGestionar} />
                      Requirió reacondicionamiento
                    </label>
                    <label>
                      <span className={styles.label}>Estado (ERP)</span>
                      {renderDropdown('estado_revision', item.estado_revision_id, (v) => handleItemUpdate(item.id, 'estado_revision_id', v), !puedeGestionar)}
                    </label>
                  </div>
                  <label>
                    <span className={styles.label}>Descripción de falla</span>
                    <DeferredField
                      tag="textarea"
                      className={styles.textarea}
                      rows={3}
                      value={item.descripcion_falla || ''}
                      onCommit={(v) => handleItemUpdate(item.id, 'descripcion_falla', v)}
                      disabled={!puedeGestionar}
                      placeholder="Describir la falla encontrada en el producto..."
                    />
                  </label>
                  {renderItemMeta(item, 'revision_usuario_id', 'revision_fecha')}
                </ModalSection>
              ))}
            </div>
          )}

          {/* ═══════════ TAB: Reclamo ML ═══════════ */}
          {activeTab === 'reclamo' && (
            <>
              <ModalSection title="Reclamo MercadoLibre">
                <div className={styles.grid3}>
                  <label>
                    <span className={styles.label}>Estado del reclamo</span>
                    {renderDropdown('estado_reclamo_ml', casoData.estado_reclamo_ml_id, (v) => setCasoData({ ...casoData, estado_reclamo_ml_id: v }), !puedeGestionar)}
                  </label>
                  <label>
                    <span className={styles.label}>ML cubrió el producto</span>
                    {renderDropdown('cobertura_ml', casoData.cobertura_ml_id, (v) => setCasoData({ ...casoData, cobertura_ml_id: v }), !puedeGestionar)}
                  </label>
                  <label>
                    <span className={styles.label}>Monto cubierto</span>
                    <input className={styles.input} type="number" step="0.01" value={casoData.monto_cubierto || ''} onChange={(e) => setCasoData({ ...casoData, monto_cubierto: e.target.value ? Number(e.target.value) : null })} disabled={!puedeGestionar} />
                  </label>
                </div>
              </ModalSection>
              {casoData.ml_id && (
                claimsLoading
                  ? <ModalLoading />
                  : casoClaims.length > 0 && <ClaimCards claims={casoClaims} />
              )}
            </>
          )}

          {/* ═══════════ TAB: Proveedor ═══════════ */}
          {activeTab === 'proveedor' && (
            <div>
              {(casoData.items || []).map((item) => (
                <ModalSection key={item.id} title={item.producto_desc || `Item #${item.id}`}>
                  <div className={styles.grid2}>
                    <label>
                      <span className={styles.label}>Proveedor</span>
                      <ProveedorAutocomplete
                        value={item.proveedor_nombre || ''}
                        suppId={item.supp_id}
                        onSelect={({ supp_id, nombre }) => handleItemUpdate(item.id, { supp_id, proveedor_nombre: nombre })}
                        disabled={!puedeGestionar}
                        inputClass={styles.input}
                      />
                    </label>
                    <label>
                      <span className={styles.label}>Estado proveedor</span>
                      {renderDropdown('estado_proveedor', item.estado_proveedor_id, (v) => handleItemUpdate(item.id, 'estado_proveedor_id', v), !puedeGestionar)}
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.listo_envio_proveedor || false} onChange={(e) => handleItemUpdate(item.id, 'listo_envio_proveedor', e.target.checked)} disabled={!puedeGestionar || item.enviado_proveedor} />
                      Listo para envio
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.enviado_proveedor || false} onChange={(e) => handleItemUpdate(item.id, 'enviado_proveedor', e.target.checked)} disabled={!puedeGestionar || !!item.shipping_id} title={item.shipping_id ? `Envio: ${item.shipping_id}` : ''} />
                      Enviado a proveedor {item.shipping_id && <span className={styles.shippingRef}>({item.shipping_id})</span>}
                    </label>
                    <label>
                      <span className={styles.label}>NC Proveedor</span>
                      <DeferredField className={styles.input} value={item.nc_proveedor || ''} onCommit={(v) => handleItemUpdate(item.id, 'nc_proveedor', v)} disabled={!puedeGestionar} />
                    </label>
                    <label>
                      <span className={styles.label}>Monto NC Proveedor</span>
                      <DeferredField className={styles.input} type="number" step="0.01" value={item.monto_nc_proveedor ?? ''} onCommit={(v) => handleItemUpdate(item.id, 'monto_nc_proveedor', v ? Number(v) : null)} disabled={!puedeGestionar} />
                    </label>
                    <label>
                      <span className={styles.label}>Fecha envío</span>
                      <input className={styles.input} type="date" value={item.fecha_envio_proveedor ? item.fecha_envio_proveedor.split('T')[0] : ''} onChange={(e) => handleItemUpdate(item.id, 'fecha_envio_proveedor', e.target.value || null)} disabled={!puedeGestionar} />
                    </label>
                    <label>
                      <span className={styles.label}>Fecha respuesta</span>
                      <input className={styles.input} type="date" value={item.fecha_respuesta_proveedor ? item.fecha_respuesta_proveedor.split('T')[0] : ''} onChange={(e) => handleItemUpdate(item.id, 'fecha_respuesta_proveedor', e.target.value || null)} disabled={!puedeGestionar} />
                    </label>
                  </div>
                </ModalSection>
              ))}
            </div>
          )}

          {/* ═══════════ TAB: Proceso ═══════════ */}
          {activeTab === 'proceso' && (
            <div>
              {!esNuevo && (
                <ModalSection title="Estado del caso">
                  <div className={styles.grid2}>
                    <label>
                      <span className={styles.label}>Estado del caso</span>
                      {renderDropdown('estado_caso', casoData.estado_caso_id, (v) => setCasoData({ ...casoData, estado_caso_id: v }), !puedeGestionar)}
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={casoData.marcado_borrar_pedido || false} onChange={(e) => setCasoData({ ...casoData, marcado_borrar_pedido: e.target.checked })} disabled={!puedeGestionar} />
                      Marcado para borrar pedido
                    </label>
                  </div>
                </ModalSection>
              )}
              {(casoData.items || []).map((item) => (
                <ModalSection key={item.id} title={item.producto_desc || `Item #${item.id}`}>
                  <div className={styles.grid3}>
                    <label>
                      <span className={styles.label}>Estado proceso</span>
                      {renderDropdown('estado_proceso', item.estado_proceso_id, (v) => handleItemUpdate(item.id, 'estado_proceso_id', v), !puedeGestionar)}
                    </label>
                    <label>
                      <span className={styles.label}>Depósito destino</span>
                      {renderDropdown('deposito_destino', item.deposito_destino_id, (v) => handleItemUpdate(item.id, 'deposito_destino_id', v), !puedeGestionar)}
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.enviado_fisicamente_deposito || false} onChange={(e) => handleItemUpdate(item.id, 'enviado_fisicamente_deposito', e.target.checked)} disabled={!puedeGestionar} />
                      Enviado físicamente
                    </label>
                  </div>
                  <div className={styles.grid3}>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.corroborar_nc || false} onChange={(e) => handleItemUpdate(item.id, 'corroborar_nc', e.target.checked)} disabled={!puedeGestionar} />
                      Corroborar NC
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.requirio_rma_interno || false} onChange={(e) => handleItemUpdate(item.id, 'requirio_rma_interno', e.target.checked)} disabled={!puedeGestionar} />
                      Requirió RMA Interno
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.requiere_nota_credito || false} onChange={(e) => handleItemUpdate(item.id, 'requiere_nota_credito', e.target.checked)} disabled={!puedeGestionar} />
                      Requiere nota de crédito
                    </label>
                  </div>
                  <div className={styles.grid3}>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.debe_facturarse || false} onChange={(e) => handleItemUpdate(item.id, 'debe_facturarse', e.target.checked)} disabled={!puedeGestionar} />
                      Otros items deben facturarse
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.listo_envio_cliente || false} onChange={(e) => handleItemUpdate(item.id, 'listo_envio_cliente', e.target.checked)} disabled={!puedeGestionar || item.enviado_cliente} />
                      Listo para envio a cliente
                    </label>
                    <label className={styles.checkLabel}>
                      <input type="checkbox" checked={item.enviado_cliente || false} onChange={(e) => handleItemUpdate(item.id, 'enviado_cliente', e.target.checked)} disabled={!puedeGestionar || !!item.shipping_cliente_id} title={item.shipping_cliente_id ? `Envio: ${item.shipping_cliente_id}` : ''} />
                      Enviado a cliente {item.shipping_cliente_id && <span className={styles.shippingRef}>({item.shipping_cliente_id})</span>}
                    </label>
                  </div>
                  <div className={styles.grid2}>
                    <label>
                      <span className={styles.label}>Observaciones</span>
                      <DeferredField
                        tag="textarea"
                        className={styles.textarea}
                        rows={2}
                        value={item.observaciones || ''}
                        onCommit={(v) => handleItemUpdate(item.id, 'observaciones', v)}
                        placeholder="Observaciones del artículo..."
                        disabled={!puedeGestionar}
                      />
                    </label>
                  </div>
                </ModalSection>
              ))}
            </div>
          )}

          {/* ═══════════ TAB: Historial ═══════════ */}
          {activeTab === 'historial' && (
            <div>
              {historial.length === 0 ? (
                <p className={styles.historialEmpty}>Sin cambios registrados</p>
              ) : (
                <div className={styles.historialList}>
                  {historial.map((h) => (
                    <div key={h.id} className={styles.historialRow}>
                      <Clock size={12} className={styles.historialIcon} />
                      <span className={styles.historialFecha}>
                        {h.created_at ? new Date(h.created_at).toLocaleString('es-AR', { hour12: false }) : '—'}
                      </span>
                      <strong className={styles.historialUsuario}>{h.usuario_nombre || `#${h.usuario_id}`}</strong>
                      <span className={styles.historialCampo}>{h.campo}:</span>
                      {h.valor_anterior && <span className={styles.historialViejo}>{h.valor_anterior}</span>}
                      <span className={styles.historialNuevo}>{h.valor_nuevo}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </>
      )}
    </ModalTesla>

    {/* Confirm dialog para eliminación */}
    {confirmDialog && (
      <ModalTesla
        isOpen={true}
        onClose={confirmDialog.onCancel}
        closeOnOverlay={false}
        title={confirmDialog.title}
        size="sm"
        footer={
          <ModalFooterButtons
            onCancel={confirmDialog.onCancel}
            cancelText="Cancelar"
            onConfirm={() => confirmDialog.onConfirm(confirmComment.trim() || null)}
            confirmText="Confirmar eliminación"
            confirmDisabled={
              confirmDialog.challengeWord
                ? confirmInput !== confirmDialog.challengeWord
                : false
            }
            confirmVariant="outline-subtle-danger"
          />
        }
      >
        <p className={styles.confirmMessage}>
          {confirmDialog.message}
        </p>
        {confirmDialog.challengeWord && (
          <label className={styles.confirmField}>
            <span className={styles.label}>
              Escribí <strong>{confirmDialog.challengeWord}</strong> para confirmar:
            </span>
            <input
              className={styles.input}
              type="text"
              value={confirmInput}
              onChange={(e) => setConfirmInput(e.target.value)}
              autoFocus
            />
          </label>
        )}
        {confirmDialog.showComment && (
          <label className={styles.confirmField}>
            <span className={styles.label}>Motivo (opcional):</span>
            <textarea
              className={styles.textarea}
              rows={2}
              value={confirmComment}
              onChange={(e) => setConfirmComment(e.target.value)}
              placeholder="Motivo de eliminación..."
            />
          </label>
        )}
      </ModalTesla>
    )}

    </>
  );
}
