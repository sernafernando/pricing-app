import { useState, useEffect, useCallback, useMemo } from 'react';
import { Package, ClipboardList, MapPin, Truck, ScanBarcode, ClipboardCheck, MinusCircle, FileText, Printer } from 'lucide-react';
import api from '../services/api';
import SearchInput from '../components/SearchInput';
import PhoneTable from '../components/kit/PhoneTable';
import styles from './PedidosPreparacion.module.css';
import TabPedidosExport from '../components/TabPedidosExport';
import TabCodigosPostales from '../components/TabCodigosPostales';
import TabEnviosFlex from '../components/TabEnviosFlex';
import TabCheckeoColecta from '../components/TabCheckeoColecta';
import TabPistoleado from '../components/TabPistoleado';
import TabEtiquetasML from '../components/TabEtiquetasML';
import OperadorPinLock from '../components/OperadorPinLock';
import useOperador from '../hooks/useOperador';
import { usePermisos } from '../contexts/PermisosContext';
import ReescribirLHModal from '../components/ReescribirLHModal';
import { usePrearmadasStats } from '../hooks/usePrearmadasStats';
import PrearmadaBadge from '../components/PrearmadaBadge';
import '../registry/preparacionTabs';

// Componente Card para mostrar producto con sus componentes.
// Exportado para que la página /produccion lo reutilice sin duplicar la lógica.
export function ProductoCard({ producto, componentes, onLoadComponentes, getBadgeClass }) {
  const [mostrarComponentes, setMostrarComponentes] = useState(false);

  const toggleComponentes = () => {
    if (!mostrarComponentes && !componentes) {
      onLoadComponentes();
    }
    setMostrarComponentes(!mostrarComponentes);
  };

  return (
    <div className={styles.card}>
      <div className={styles.cardHeader}>
        <div className={styles.cardProducto}>
          <strong className={styles.cardCodigo}>{producto.item_code || '-'}</strong>
          <span className={styles.cardDescripcion}>{producto.item_desc || '-'}</span>
        </div>
        <button 
          className={styles.cardToggle}
          onClick={toggleComponentes}
          title="Ver componentes"
        >
          {mostrarComponentes ? '▼' : '▶'}
        </button>
      </div>

      <div className={styles.cardStats}>
        <div className={styles.cardStat}>
          <span className={styles.cardStatLabel}>Cantidad</span>
          <span className={styles.cardStatValue}>{Math.round(producto.cantidad)}</span>
        </div>
        <div className={styles.cardStat}>
          <span className={styles.cardStatLabel}>Paquetes</span>
          <span className={styles.cardStatValue}>{producto.prepara_paquete}</span>
        </div>
        <div className={styles.cardStat}>
          <span className={styles.cardStatLabel}>Tipo Envío</span>
          <span className={`${styles.badge} ${getBadgeClass(producto.ml_logistic_type)}`}>
            {producto.ml_logistic_type || 'N/A'}
          </span>
        </div>
      </div>

      {mostrarComponentes && (
        <div className={styles.cardComponentes}>
          <div className={styles.componentesHeader}>
            <strong>Componentes:</strong>
          </div>
          {!componentes ? (
            <div className={styles.componentesLoading}>Cargando...</div>
          ) : componentes.length === 0 ? (
            <div className={styles.componentesEmpty}>Sin componentes asociados</div>
          ) : (
            <div className={styles.componentesList}>
              {componentes.map((comp) => {
                const esNegativo = comp.cantidad < 0;
                return (
                  <div
                    key={comp.item_id}
                    className={`${styles.componenteItem} ${esNegativo ? styles.componenteItemNegativo : ''}`}
                  >
                    {esNegativo && (
                      <MinusCircle
                        size={14}
                        className={styles.componenteIconoNegativo}
                        aria-label="Se reemplaza del producto original"
                      />
                    )}
                    <div className={styles.componenteInfo}>
                      <strong>{comp.item_code}</strong>
                      <span>{comp.item_desc}</span>
                      {esNegativo && (
                        <small className={styles.componenteReemplaza}>se reemplaza</small>
                      )}
                    </div>
                    <div className={`${styles.componenteCantidad} ${esNegativo ? styles.componenteCantidadNegativa : ''}`}>
                      x {comp.cantidad}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function PedidosPreparacion() {
  const { tienePermiso } = usePermisos();
  const operador = useOperador();
  
  const [resumen, setResumen] = useState([]);
  const [estadisticas, setEstadisticas] = useState(null);
  const [tiposEnvio, setTiposEnvio] = useState([]);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);

  // Tab activa — se resuelve dinámicamente según permisos
  // `?tab=envios-flex&fecha=2026-12-29&envio=MAN_...`: the link of a shipment in its venta por fuera.
  const [pedido, setPedido] = useState(() => Object.fromEntries(new URLSearchParams(window.location.search)));
  const [tabActiva, setTabActiva] = useState('');
  const elegirTab = (tab) => {
    setPedido({}); // the link opens it once, not each time that somebody comes back to the tab
    setTabActiva(tab);
  };

  // Filtros
  const [tipoEnvio, setTipoEnvio] = useState('');
  const [search, setSearch] = useState('');
  const [vistaProduccion, setVistaProduccion] = useState(false);
  const [modoVista, setModoVista] = useState('lista'); // 'lista' o 'cards'
  const [componentes, setComponentes] = useState({}); // Cache de componentes por item_id

  // Estados para banlist y prearmado
  const [procesando, setProcesando] = useState(new Set());
  const [modalPrearmado, setModalPrearmado] = useState(null); // { item_id, item_code, item_desc, cantidad_actual }
  const [modalBanlist, setModalBanlist] = useState(false);
  const [modalReescribirLH, setModalReescribirLH] = useState(false);
  const [banlist, setBanlist] = useState([]);
  const [modalAgregarPrearmado, setModalAgregarPrearmado] = useState(false);
  const [busquedaPrearmado, setBusquedaPrearmado] = useState('');
  const [resultadosBusqueda, setResultadosBusqueda] = useState([]);

  // Permisos
  const puedeGestionarBanlist = tienePermiso('admin.gestionar_produccion_banlist');
  const puedeMarcarPrearmado = tienePermiso('produccion.marcar_prearmado');
  const puedeVerPreparacion = tienePermiso('produccion.ver_preparacion');
  const puedeVerPendientes = tienePermiso('pedidos.ver_pendientes');
  const puedeVerCodigosPostales = tienePermiso('envios_flex.ver_codigos_postales');
  const puedeVerEnviosFlex = tienePermiso('envios_flex.ver');
  const puedeVerCheckeoColecta = tienePermiso('envios_flex.ver');
  const puedeVerPistoleado = tienePermiso('envios_flex.pistoleado');
  const puedeVerEtiquetasML = tienePermiso('preparacion.etiquetas_ml');
  const puedeReescribirLH = tienePermiso('etiquetas.reescribir_lh');

  // Prearmadas stats for visible items in the current pedido
  const prearmadasItemIds = useMemo(
    () => resumen.map((r) => r.item_id).filter(Boolean).slice(0, 100),
    [resumen],
  );
  const { statsById: prearmadasStats } = usePrearmadasStats(prearmadasItemIds);

  // Seleccionar primera tab disponible según permisos
  useEffect(() => {
    if (tabActiva) return; // ya seleccionada
    const tabs = [
      { key: 'preparacion', tiene: puedeVerPreparacion },
      { key: 'export', tiene: puedeVerPendientes },
      { key: 'codigos-postales', tiene: puedeVerCodigosPostales },
      { key: 'envios-flex', tiene: puedeVerEnviosFlex },
      { key: 'checkeo-colecta', tiene: puedeVerCheckeoColecta },
      { key: 'pistoleado', tiene: puedeVerPistoleado },
      { key: 'etiquetas-ml', tiene: puedeVerEtiquetasML },
    ];
    const primera = tabs.find((t) => t.tiene && t.key === pedido.tab) ?? tabs.find((t) => t.tiene);
    if (primera) setTabActiva(primera.key);
  }, [tabActiva, pedido.tab, puedeVerPreparacion, puedeVerPendientes, puedeVerCodigosPostales, puedeVerEnviosFlex, puedeVerCheckeoColecta, puedeVerPistoleado, puedeVerEtiquetasML]);

  // Abrir modal de pre-armado
  const abrirModalPrearmado = (producto) => {
    if (!puedeMarcarPrearmado) {
      alert('No tenés permiso para marcar productos como pre-armados');
      return;
    }
    
    setModalPrearmado({
      item_id: producto.item_id,
      item_code: producto.item_code,
      item_desc: producto.item_desc,
      cantidad_actual: producto.cantidad_prearmada || 0,
      cantidad_pendiente: Math.round(producto.cantidad)
    });
  };

  // Guardar cantidad pre-armada
  const guardarPrearmado = async () => {
    const cantidad = parseInt(document.getElementById('input-prearmado').value);
    
    if (isNaN(cantidad) || cantidad < 0) {
      alert('Ingresá una cantidad válida');
      return;
    }
    
    if (cantidad === 0) {
      // Si es 0, desmarcar
      await desmarcarPrearmado(modalPrearmado.item_id);
      setModalPrearmado(null);
      return;
    }
    
    setProcesando(prev => new Set([...prev, modalPrearmado.item_id]));
    
    try {
      await api.post(`/produccion-prearmado/${modalPrearmado.item_id}`, 
        { cantidad }
      );
      
      // Actualizar estado local
      setResumen(prev => prev.map(item => 
        item.item_id === modalPrearmado.item_id 
          ? { ...item, esta_prearmado: true, cantidad_prearmada: cantidad }
          : item
      ));
      
      setModalPrearmado(null);
      
    } catch (error) {
      console.error('Error marcando prearmado:', error);
      alert('Error al marcar pre-armado: ' + (error.response?.data?.detail || error.message));
    } finally {
      setProcesando(prev => {
        const newSet = new Set(prev);
        newSet.delete(modalPrearmado.item_id);
        return newSet;
      });
    }
  };
  
  // Desmarcar pre-armado
  const desmarcarPrearmado = async (itemId) => {
    setProcesando(prev => new Set([...prev, itemId]));
    
    try {
      await api.delete(`/produccion-prearmado/${itemId}`);
      
      setResumen(prev => prev.map(item => 
        item.item_id === itemId 
          ? { ...item, esta_prearmado: false, cantidad_prearmada: 0 }
          : item
      ));
      
    } catch (error) {
      console.error('Error desmarcando prearmado:', error);
      alert('Error al desmarcar pre-armado: ' + (error.response?.data?.detail || error.message));
    } finally {
      setProcesando(prev => {
        const newSet = new Set(prev);
        newSet.delete(itemId);
        return newSet;
      });
    }
  };

  // Bannear producto
  // Cargar banlist
  const cargarBanlist = async () => {
    try {
      const response = await api.get('/produccion-banlist');
      setBanlist(response.data);
    } catch (error) {
      console.error('Error cargando banlist:', error);
    }
  };

  // Abrir modal de banlist
  const abrirModalBanlist = () => {
    if (!puedeGestionarBanlist) {
      alert('No tenés permiso para gestionar el banlist de producción');
      return;
    }
    cargarBanlist();
    setModalBanlist(true);
  };

  // Bannear producto
  const bannearProducto = async (itemId, itemCode, itemDesc) => {
    if (!puedeGestionarBanlist) {
      alert('No tenés permiso para gestionar el banlist de producción');
      return;
    }
    
    const motivo = prompt(`¿Por qué querés bannear "${itemCode} - ${itemDesc}" de la vista de producción?`);
    if (!motivo || motivo.trim() === '') return;
    
    setProcesando(prev => new Set([...prev, itemId]));
    
    try {
      await api.post('/produccion-banlist', {
        item_id: itemId,
        motivo: motivo.trim()
      });
      
      alert('✅ Producto baneado de la vista de producción');
      
      // Quitar de la lista local
      setResumen(prev => prev.filter(item => item.item_id !== itemId));
      
    } catch (error) {
      console.error('Error baneando producto:', error);
      alert('Error al bannear producto: ' + (error.response?.data?.detail || error.message));
    } finally {
      setProcesando(prev => {
        const newSet = new Set(prev);
        newSet.delete(itemId);
        return newSet;
      });
    }
  };

  // Quitar de banlist
  const quitarDeBanlist = async (itemId) => {
    if (!confirm('¿Seguro que querés quitar este producto del banlist?')) return;
    
    try {
      await api.delete(`/produccion-banlist/${itemId}`);
      
      // Actualizar lista local
      setBanlist(prev => prev.filter(b => b.item_id !== itemId));
      
      alert('✅ Producto removido del banlist');
      
    } catch (error) {
      console.error('Error quitando de banlist:', error);
      alert('Error: ' + (error.response?.data?.detail || error.message));
    }
  };

  // Buscar productos para agregar a pre-armado
  const buscarProductosParaPrearmar = async (termino) => {
    if (!termino || termino.length < 3) {
      setResultadosBusqueda([]);
      return;
    }

    try {
      const response = await api.get('/productos', {
        params: {
          search: termino,
          page: 1,
          page_size: 20
        }
      });
      
      setResultadosBusqueda(response.data.productos || []);
    } catch (error) {
      console.error('Error buscando productos:', error);
    }
  };

  // Agregar producto a pre-armado manualmente
  const agregarPrearmadoManual = async (producto) => {
    const cantidad = parseInt(prompt(`¿Cuántas unidades de "${producto.codigo}" estás pre-armando?`, '1'));
    
    if (isNaN(cantidad) || cantidad <= 0) {
      alert('Cantidad inválida');
      return;
    }

    try {
      await api.post(`/produccion-prearmado/${producto.item_id}`, 
        { cantidad }
      );
      
      alert(`✅ Pre-armado agregado: ${cantidad} unidades de ${producto.codigo}`);
      setModalAgregarPrearmado(false);
      setBusquedaPrearmado('');
      setResultadosBusqueda([]);
      
      // Refrescar datos si estamos en la vista
      cargarDatos();
      
    } catch (error) {
      console.error('Error agregando pre-armado:', error);
      alert('Error: ' + (error.response?.data?.detail || error.message));
    }
  };

  const cargarTiposEnvio = useCallback(async () => {
    try {
      const response = await api.get('/pedidos-preparacion/tipos-envio');
      setTiposEnvio(response.data);
    } catch (error) {
      console.error('Error cargando tipos de envío:', error);
    }
  }, []);

  const cargarEstadisticas = useCallback(async () => {
    try {
      const response = await api.get('/pedidos-preparacion/estadisticas');
      setEstadisticas(response.data);
    } catch (error) {
      console.error('Error cargando estadísticas:', error);
    }
  }, []);

  const cargarDatos = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (tipoEnvio) params.append('logistic_type', tipoEnvio);
      if (search) params.append('search', search);
      if (vistaProduccion) params.append('vista_produccion', 'true');

      console.log('[PedidosPreparacion] Cargando con params:', {
        tipoEnvio,
        search,
        vistaProduccion,
        url: `/pedidos-preparacion/resumen?${params}`
      });

      const response = await api.get(`/pedidos-preparacion/resumen?${params}`);
      console.log('[PedidosPreparacion] Resultados:', response.data.length, 'productos');
      setResumen(response.data);
    } catch (error) {
      console.error('Error cargando datos:', error);
    } finally {
      setLoading(false);
    }
  }, [tipoEnvio, search, vistaProduccion]);

  const sincronizarDatos = async () => {
    setSyncing(true);
    try {
      await api.post('/pedidos-preparacion/sync', {});
      // Recargar todo después de sincronizar
      await Promise.all([cargarDatos(), cargarEstadisticas(), cargarTiposEnvio()]);
    } catch (error) {
      console.error('Error sincronizando:', error);
    } finally {
      setSyncing(false);
    }
  };

  const cargarComponentes = useCallback(async (itemId) => {
    try {
      const response = await api.get(`/pedidos-preparacion/componentes/${itemId}`);
      setComponentes(prev => ({ ...prev, [itemId]: response.data }));
    } catch (error) {
      console.error('Error cargando componentes:', error);
      setComponentes(prev => ({ ...prev, [itemId]: [] }));
    }
  }, []);

  useEffect(() => {
    cargarTiposEnvio();
    cargarEstadisticas();
  }, [cargarTiposEnvio, cargarEstadisticas]);

  useEffect(() => {
    cargarDatos();
  }, [cargarDatos]);

  const formatearFecha = (fecha) => {
    if (!fecha) return '-';
    const date = new Date(fecha);
    return date.toLocaleString('es-AR', {
      day: '2-digit',
      month: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false
    });
  };

  const getBadgeClass = (tipo) => {
    switch (tipo?.toLowerCase()) {
      case 'turbo': return styles.badgeTurbo;
      case 'self_service': return styles.badgeSelfService;
      case 'cross_docking': return styles.badgeCrossDocking;
      case 'drop_off': return styles.badgeDropOff;
      case 'xd_drop_off': return styles.badgeXdDropOff;
      default: return styles.badgeDefault;
    }
  };

  return (
    <div className={styles.container}>
      <div className={styles.header}>
        <h1 className={styles.title}>Envíos Pendientes</h1>
        {puedeReescribirLH && (
          <button
            onClick={() => setModalReescribirLH(true)}
            className={styles.agregarPrearmadoBtn}
            title="Corregir offset vertical ^LH en etiquetas ZPL"
          >
            <FileText size={16} /> Corregir ^LH
          </button>
        )}
      </div>

      {/* Navegación por Tabs */}
      <div className={styles.tabsContainer}>
        {puedeVerPreparacion && (
          <button
            className={`${styles.tabBtn} ${tabActiva === 'preparacion' ? styles.tabActiva : ''}`}
            onClick={() => elegirTab('preparacion')}
          >
            <Package size={16} /> Preparación
          </button>
        )}
        {puedeVerPendientes && (
          <button
            className={`${styles.tabBtn} ${tabActiva === 'export' ? styles.tabActiva : ''}`}
            onClick={() => elegirTab('export')}
          >
            <ClipboardList size={16} /> Pedidos Pendientes
          </button>
        )}
        {puedeVerCodigosPostales && (
          <button
            className={`${styles.tabBtn} ${tabActiva === 'codigos-postales' ? styles.tabActiva : ''}`}
            onClick={() => elegirTab('codigos-postales')}
          >
            <MapPin size={16} /> Códigos Postales
          </button>
        )}
        {puedeVerEnviosFlex && (
          <button
            className={`${styles.tabBtn} ${tabActiva === 'envios-flex' ? styles.tabActiva : ''}`}
            onClick={() => elegirTab('envios-flex')}
          >
            <Truck size={16} /> Envíos Flex
          </button>
        )}
        {puedeVerCheckeoColecta && (
          <button
            className={`${styles.tabBtn} ${tabActiva === 'checkeo-colecta' ? styles.tabActiva : ''}`}
            onClick={() => elegirTab('checkeo-colecta')}
          >
            <ClipboardCheck size={16} /> Checkeo Colecta
          </button>
        )}
        {puedeVerPistoleado && (
          <button
            className={`${styles.tabBtn} ${tabActiva === 'pistoleado' ? styles.tabActiva : ''}`}
            onClick={() => elegirTab('pistoleado')}
          >
            <ScanBarcode size={16} /> Pistoleado
          </button>
        )}
        {puedeVerEtiquetasML && (
          <button
            className={`${styles.tabBtn} ${tabActiva === 'etiquetas-ml' ? styles.tabActiva : ''}`}
            onClick={() => elegirTab('etiquetas-ml')}
          >
            <Printer size={16} /> Etiquetas ML
          </button>
        )}
      </div>

      {/* Contenido condicional según tab activa */}
      {tabActiva === 'preparacion' ? (
        <>
          {/* Botones de control del tab Preparación */}
          <div className={styles.tabControls}>
            <button onClick={cargarDatos} className={styles.refreshBtn} disabled={loading}>
              Actualizar
            </button>
            <button
              onClick={sincronizarDatos}
              className={styles.syncBtn}
              disabled={syncing}
            >
              {syncing ? 'Sincronizando...' : 'Sincronizar ERP'}
            </button>
            {puedeGestionarBanlist && (
              <button
                onClick={abrirModalBanlist}
                className={styles.banlistBtn}
                title="Gestionar productos baneados"
              >
                🚫 Banlist ({banlist.length})
              </button>
            )}
            {puedeMarcarPrearmado && (
              <button
                onClick={() => setModalAgregarPrearmado(true)}
                className={styles.agregarPrearmadoBtn}
                title="Agregar producto a pre-armado manualmente"
              >
                + Pre-armado
              </button>
            )}
          </div>
        
          {/* Estadísticas */}
          {estadisticas && (
            <div className={styles.statsGrid}>
              <div className={styles.statCard}>
                <div className={styles.statValue}>{estadisticas.total_items}</div>
                <div className={styles.statLabel}>Items distintos</div>
              </div>
              <div className={styles.statCard}>
                <div className={styles.statValue}>{Math.round(estadisticas.total_unidades)}</div>
                <div className={styles.statLabel}>Unidades total</div>
              </div>
              <div className={styles.statCard}>
                <div className={styles.statValue}>{estadisticas.total_paquetes}</div>
                <div className={styles.statLabel}>Paquetes total</div>
              </div>
              {estadisticas.por_tipo_envio?.map((tipo) => (
                <div key={tipo.tipo} className={styles.statCard}>
                  <div className={styles.statValue}>{Math.round(tipo.unidades)}</div>
                  <div className={styles.statLabel}>{tipo.tipo}</div>
                  <div className={styles.statSub}>{tipo.paquetes} paquetes</div>
                </div>
              ))}
            </div>
          )}

          {/* Última actualización */}
          {estadisticas?.ultima_actualizacion && (
            <div className={styles.ultimaActualizacion}>
              Ultima actualizacion: {formatearFecha(estadisticas.ultima_actualizacion)}
              <span className={styles.updateInfo}>(se actualiza cada 5 min)</span>
            </div>
          )}

          {/* Filtros */}
          <div className={styles.filtrosContainer}>
            <div className={styles.filtrosRow}>
              <button
                className={`${styles.vistaBtn} ${vistaProduccion ? styles.vistaActiva : ''}`}
                onClick={() => setVistaProduccion(!vistaProduccion)}
              >
                Vista Produccion
              </button>

              <div className={styles.modoVistaButtons}>
                <button
                  className={`${styles.modoVistaBtn} ${modoVista === 'lista' ? styles.modoVistaActivo : ''}`}
                  onClick={() => setModoVista('lista')}
                  title="Vista Lista"
                >
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <line x1="3" y1="6" x2="21" y2="6" />
                    <line x1="3" y1="12" x2="21" y2="12" />
                    <line x1="3" y1="18" x2="21" y2="18" />
                  </svg>
                </button>
                <button
                  className={`${styles.modoVistaBtn} ${modoVista === 'cards' ? styles.modoVistaActivo : ''}`}
                  onClick={() => setModoVista('cards')}
                  title="Vista Cards"
                >
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <rect x="3" y="3" width="7" height="7" />
                    <rect x="14" y="3" width="7" height="7" />
                    <rect x="3" y="14" width="7" height="7" />
                    <rect x="14" y="14" width="7" height="7" />
                  </svg>
                </button>
              </div>

              <select
                value={tipoEnvio}
                onChange={(e) => setTipoEnvio(e.target.value)}
                className={styles.select}
              >
                <option value="">Todos los envios</option>
                {tiposEnvio.map((t) => (
                  <option key={t} value={t}>{t}</option>
                ))}
              </select>

              <SearchInput
                value={search}
                onChange={setSearch}
                placeholder="Buscar codigo o descripcion..."
                className={styles.searchInput}
                size="sm"
              />
            </div>
            {vistaProduccion && (
              <div className={styles.vistaInfo}>
                Filtrando: EAN con guion + Notebooks, NB, PC ARMADA, AIO
              </div>
            )}
          </div>

          {/* Contenido */}
          {loading ? (
            <div className={styles.loading}>Cargando pedidos...</div>
          ) : modoVista === 'lista' ? (
            <PhoneTable className={styles.tableContainer} hint>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Producto</th>
                    <th>Cantidad</th>
                    <th>Paquetes</th>
                    <th>Tipo Envio</th>
                    <th>Acciones</th>
                  </tr>
                </thead>
                <tbody>
                  {resumen.length === 0 ? (
                    <tr>
                      <td colSpan={5} className={styles.empty}>No hay datos para mostrar</td>
                    </tr>
                  ) : (
                    resumen.map((r) => (
                      <tr key={r.id}>
                        <td>
                          <div className={styles.producto}>
                            <strong>{r.item_code || '-'}</strong>
                            <PrearmadaBadge stats={prearmadasStats[r.item_id]} />
                            <span className={styles.descripcion}>{r.item_desc || '-'}</span>
                            {r.esta_prearmado && (
                              <span className={styles.badgePrearmado} title={`Pre-armando: ${r.cantidad_prearmada} unidades`}>
                                🔧 {r.cantidad_prearmada} pre-armando
                              </span>
                            )}
                          </div>
                        </td>
                        <td className={styles.cantidadGrande}>{r.cantidad}</td>
                        <td className={styles.cantidad}>{r.prepara_paquete}</td>
                        <td>
                          <span className={`${styles.badge} ${getBadgeClass(r.ml_logistic_type)}`}>
                            {r.ml_logistic_type || 'N/A'}
                          </span>
                        </td>
                        <td>
                          <div className={styles.accionesContainer}>
                            {puedeMarcarPrearmado && (
                              <button
                                className={`${styles.btnPrearmado} ${r.esta_prearmado ? styles.btnPrearmadoActivo : ''}`}
                                onClick={() => abrirModalPrearmado(r)}
                                disabled={procesando.has(r.item_id)}
                                title={r.esta_prearmado ? `Pre-armando: ${r.cantidad_prearmada}` : "Marcar como pre-armado"}
                              >
                                {procesando.has(r.item_id) ? '⏳' : (r.esta_prearmado ? `✓ ${r.cantidad_prearmada}` : '🔧 Pre-armar')}
                              </button>
                            )}
                            {vistaProduccion && puedeGestionarBanlist && (
                              <button
                                className={styles.btnBannear}
                                onClick={() => bannearProducto(r.item_id, r.item_code, r.item_desc)}
                                disabled={procesando.has(r.item_id)}
                                title="Bannear de vista producción"
                              >
                                🚫
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </PhoneTable>
          ) : (
            <div className={styles.cardsContainer}>
              {resumen.length === 0 ? (
                <div className={styles.empty}>No hay datos para mostrar</div>
              ) : (
                resumen.map((r) => (
                  <ProductoCard
                    key={r.id}
                    producto={r}
                    componentes={componentes[r.item_id]}
                    onLoadComponentes={() => cargarComponentes(r.item_id)}
                    getBadgeClass={getBadgeClass}
                  />
                ))
              )}
            </div>
          )}

          {/* Contador de resultados */}
          <div className={styles.footer}>
            <span>Mostrando {resumen.length} productos</span>
          </div>
        </>
      ) : tabActiva === 'export' ? (
        <TabPedidosExport />
      ) : tabActiva === 'codigos-postales' ? (
        <TabCodigosPostales />
      ) : tabActiva === 'envios-flex' ? (
        <OperadorPinLock
          tabKey="envios-flex"
          pagePath="/pedidos-preparacion"
          operador={operador}
        >
          <TabEnviosFlex operador={operador} fecha={pedido.fecha} envio={pedido.envio} />
        </OperadorPinLock>
      ) : tabActiva === 'checkeo-colecta' ? (
        <TabCheckeoColecta />
      ) : tabActiva === 'etiquetas-ml' ? (
        <OperadorPinLock
          tabKey="etiquetas-ml"
          pagePath="/pedidos-preparacion"
          operador={operador}
        >
          <TabEtiquetasML />
        </OperadorPinLock>
      ) : (
        <OperadorPinLock
          tabKey="pistoleado"
          pagePath="/pedidos-preparacion"
          operador={operador}
        >
          <TabPistoleado operador={operador} />
        </OperadorPinLock>
      )}

      {/* Modal Pre-armado */}
      {modalPrearmado && (
        <div className={styles.modalOverlay} onClick={() => setModalPrearmado(null)}>
          <div className={styles.modalContent} onClick={(e) => e.stopPropagation()}>
            <div className={styles.modalHeader}>
              <h3>🔧 Pre-armar Producto</h3>
              <button className={styles.modalClose} onClick={() => setModalPrearmado(null)}>×</button>
            </div>
            
            <div className={styles.modalBody}>
              <div className={styles.modalProducto}>
                <strong>{modalPrearmado.item_code}</strong>
                <span>{modalPrearmado.item_desc}</span>
              </div>
              
              <div className={styles.modalInfo}>
                <div className={styles.modalInfoItem}>
                  <span>Cantidad pendiente:</span>
                  <strong>{modalPrearmado.cantidad_pendiente}</strong>
                </div>
                <div className={styles.modalInfoItem}>
                  <span>Actualmente pre-armando:</span>
                  <strong>{modalPrearmado.cantidad_actual}</strong>
                </div>
              </div>
              
              <div className={styles.modalInput}>
                <label htmlFor="input-prearmado">¿Cuántas unidades estás pre-armando?</label>
                <input
                  id="input-prearmado"
                  type="number"
                  min="0"
                  max={modalPrearmado.cantidad_pendiente}
                  defaultValue={modalPrearmado.cantidad_actual}
                  className={styles.inputCantidad}
                  autoFocus
                  onKeyPress={(e) => e.key === 'Enter' && guardarPrearmado()}
                />
                <small>Ingresá 0 para desmarcar</small>
              </div>
            </div>
            
            <div className={styles.modalFooter}>
              <button className={styles.btnCancelar} onClick={() => setModalPrearmado(null)}>
                Cancelar
              </button>
              <button className={styles.btnGuardar} onClick={guardarPrearmado}>
                Guardar
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal Banlist */}
      {modalBanlist && (
        <div className={styles.modalOverlay} onClick={() => setModalBanlist(false)}>
          <div className={styles.modalContent} onClick={(e) => e.stopPropagation()}>
            <div className={styles.modalHeader}>
              <h3>🚫 Productos Baneados de Vista Producción</h3>
              <button className={styles.modalClose} onClick={() => setModalBanlist(false)}>×</button>
            </div>
            
            <div className={styles.modalBody}>
              {banlist.length === 0 ? (
                <div className={styles.emptyBanlist}>
                  No hay productos en el banlist
                </div>
              ) : (
                <PhoneTable className={styles.banlistTable}>
                  <table>
                    <thead>
                      <tr>
                        <th>Item ID</th>
                        <th>Motivo</th>
                        <th>Fecha</th>
                        <th>Acción</th>
                      </tr>
                    </thead>
                    <tbody>
                      {banlist.map(b => (
                        <tr key={b.id}>
                          <td><strong>{b.item_id}</strong></td>
                          <td>{b.motivo || '-'}</td>
                          <td>{new Date(b.fecha_creacion).toLocaleDateString()}</td>
                          <td>
                            <button
                              className={styles.btnDesbanear}
                              onClick={() => quitarDeBanlist(b.item_id)}
                            >
                              ✓ Quitar
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </PhoneTable>
              )}
            </div>
            
            <div className={styles.modalFooter}>
              <button className={styles.btnCancelar} onClick={() => setModalBanlist(false)}>
                Cerrar
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modal Corregir etiquetas ^LH */}
      {modalReescribirLH && (
        <ReescribirLHModal onClose={() => setModalReescribirLH(false)} />
      )}

      {/* Modal Agregar Pre-armado Manual */}
      {modalAgregarPrearmado && (
        <div className={styles.modalOverlay} onClick={() => setModalAgregarPrearmado(false)}>
          <div className={styles.modalContent} onClick={(e) => e.stopPropagation()}>
            <div className={styles.modalHeader}>
              <h3>➕ Agregar Pre-Armado Manual</h3>
              <button className={styles.modalClose} onClick={() => setModalAgregarPrearmado(false)}>×</button>
            </div>
            
            <div className={styles.modalBody}>
              <div className={styles.modalInput}>
                <label>Buscar producto (código o descripción):</label>
                <input
                  type="text"
                  value={busquedaPrearmado}
                  onChange={(e) => {
                    setBusquedaPrearmado(e.target.value);
                    buscarProductosParaPrearmar(e.target.value);
                  }}
                  placeholder="Ingresá al menos 3 caracteres..."
                  className={styles.inputCantidad}
                  autoFocus
                />
              </div>
              
              {resultadosBusqueda.length > 0 && (
                <div className={styles.resultadosBusqueda}>
                  {resultadosBusqueda.map(p => (
                    <div 
                      key={p.item_id} 
                      className={styles.resultadoItem}
                      onClick={() => agregarPrearmadoManual(p)}
                    >
                      <strong>{p.codigo}</strong>
                      <span>{p.descripcion}</span>
                      <small>Stock: {p.stock || 0}</small>
                    </div>
                  ))}
                </div>
              )}
            </div>
            
            <div className={styles.modalFooter}>
              <button className={styles.btnCancelar} onClick={() => setModalAgregarPrearmado(false)}>
                Cancelar
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
