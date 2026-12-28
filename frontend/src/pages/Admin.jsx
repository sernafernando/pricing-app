import { useState, useEffect } from 'react';
import { RefreshCw, Loader2, Eraser } from 'lucide-react';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import styles from './Admin.module.css';
import phone from '../styles/phone.module.css';
import ModalTesla, { ModalFooterButtons } from '../components/ModalTesla';
import Toast from '../components/Toast';
import { useToast } from '../hooks/useToast';
import PanelComisiones from '../components/PanelComisiones';
import PanelConstantesPricing from '../components/PanelConstantesPricing';
import ClasicaAutoDeletePanel from '../components/clasicaAutoDelete/ClasicaAutoDeletePanel';
import PanelEmpresas from '../components/PanelEmpresas';
import PanelPermisos from '../components/PanelPermisos';
import PanelRoles from '../components/PanelRoles';
import PanelMailBuzones from '../components/PanelMailBuzones';
import PanelMailDominios from '../components/PanelMailDominios';
import PanelMailFirmas from '../components/PanelMailFirmas';
import PanelGbpWsVendedores from '../components/PanelGbpWsVendedores';
import PanelSubcategorias from '../components/PanelSubcategorias';
import PanelTiendasOficiales from '../components/PanelTiendasOficiales';
import PanelMarcasVisibles from '../components/PanelMarcasVisibles';
import { registrarPagina } from '../registry/tabRegistry';

registrarPagina({
  pagePath: '/admin',
  pageLabel: 'Admin',
  tabs: [
    { tabKey: 'general', label: 'General' },
    { tabKey: 'empresas', label: 'Empresas' },
    { tabKey: 'comisiones', label: 'Comisiones' },
    { tabKey: 'subcategorias', label: 'Subcategorías' },
    { tabKey: 'constantes', label: 'Constantes Pricing' },
    { tabKey: 'borrado-clasica', label: 'Borrado Clásica' },
    { tabKey: 'tiendas', label: 'Tiendas Oficiales' },
    { tabKey: 'marcas-visibles', label: 'Marcas sin stock' },
    { tabKey: 'permisos', label: 'Usuarios' },
    { tabKey: 'roles', label: 'Roles' },
    { tabKey: 'mail', label: 'Mail' }, // shown only with mail.administrar
    { tabKey: 'gbp-ws', label: 'Usuarios GBP' }, // shown only with gbp.ws_vendedores
  ],
});

export default function Admin() {
  const { tienePermiso } = usePermisos();
  // The bulk cleanup endpoints require admin.limpieza_masiva, not just panel access.
  const puedeLimpiezaMasiva = tienePermiso('admin.limpieza_masiva');
  const puedeMail = tienePermiso('mail.administrar');
  const puedeGbpWs = tienePermiso('gbp.ws_vendedores');
  const { toast, showToast, hideToast } = useToast(4000);
  // `?tab=borrado-clasica&buscar=<código>`: the link to a product's deleted Clásica prices ("Ver borrados").
  const [enlace] = useState(() => new URLSearchParams(window.location.search));
  const [tabActiva, setTabActiva] = useState(enlace.get('tab') === 'borrado-clasica' ? 'borrado-clasica' : 'general');
  const [sincronizando, setSincronizando] = useState(false);
  const [sincronizandoIva, setSincronizandoIva] = useState(false);
  const [logSync, setLogSync] = useState([]);
  const [tipoCambio, setTipoCambio] = useState(null);

  // Modal de confirmación de limpieza
  const [mostrarModalLimpieza, setMostrarModalLimpieza] = useState(false);
  const [tipoLimpieza, setTipoLimpieza] = useState(''); // 'rebate' o 'web-transferencia'
  const [palabraVerificacion, setPalabraVerificacion] = useState('');
  const [palabraObjetivo, setPalabraObjetivo] = useState('');

  // Modal de confirmación de sincronización (Todo / IVA)
  const [confirmSyncTipo, setConfirmSyncTipo] = useState(null); // 'todo' | 'iva' | null

  useEffect(() => {
    cargarDatos();
  }, []);

  const cargarDatos = async () => {
    try {
      // Cargar tipo de cambio actual
      const tcRes = await api.get('/tipo-cambio/actual');
      setTipoCambio(tcRes.data);
    } catch (error) {
      console.error('Error cargando datos:', error);
    }
  };

  const agregarLog = (msg) => {
    setLogSync(prev => [...prev, `[${new Date().toLocaleTimeString('es-AR', { hour12: false })}] ${msg}`]);
  };

  const sincronizarTodo = async () => {
    setSincronizando(true);
    setLogSync([]);
    
    try {
      agregarLog('Sincronizando tipo de cambio...');
      await api.post('/sync-tipo-cambio', {});
      agregarLog('✓ Tipo de cambio sincronizado');
      
      agregarLog('Sincronizando productos ERP...');
      const erpRes = await api.post('/sync', {});
      // Mostrar resultados ERP
      if (erpRes.data.erp) {
        const totalErp = (erpRes.data.erp.productos_nuevos || 0) + (erpRes.data.erp.productos_actualizados || 0);
        agregarLog(`✓ ERP: ${totalErp} productos sincronizados (${erpRes.data.erp.productos_nuevos || 0} nuevos, ${erpRes.data.erp.productos_actualizados || 0} actualizados)`);
      }
      
      // Mostrar resultados precios ML
      if (erpRes.data.precios_ml) {
        const totalPrecios = erpRes.data.precios_ml.exitosos || 0;
        agregarLog(`✓ Precios ML: ${totalPrecios} precios actualizados en ${erpRes.data.precios_ml.listas_procesadas?.length || 0} listas`);
        
        erpRes.data.precios_ml.listas_procesadas?.forEach(lista => {
          agregarLog(`  → ${lista.nombre}: ${lista.items} items`);
        });
      }
      
      agregarLog('Sincronizando publicaciones ML...');
      const mlRes = await api.post('/sync-ml', {});
      agregarLog(`✓ ML: ${mlRes.data.total_publicaciones || 0} publicaciones`);
      
      agregarLog('Sincronizando ofertas...');
      const sheetsRes = await api.post('/sync-sheets', {});
      agregarLog(`✓ Ofertas: ${sheetsRes.data.total} sincronizadas`);
      
      agregarLog('Recalculando markups...');
      const markupRes = await api.post('/recalcular-markups', {});
      agregarLog(`✓ Markups: ${markupRes.data.actualizados} actualizados`);
      
      agregarLog('=== SINCRONIZACIÓN COMPLETADA ===');
      cargarDatos();
    } catch (error) {
      agregarLog(`❌ Error: ${error.message}`);
    } finally {
      setSincronizando(false);
    }
  };

  const sincronizarIva = async () => {
    setSincronizandoIva(true);
    setLogSync([]);

    try {
      agregarLog('Sincronizando impuestos (IVA)...');
      const ivaRes = await api.post('/sync-iva', {});
      agregarLog(`✓ IVA: ${ivaRes.data.insertados || 0} insertados, ${ivaRes.data.items_reemplazados || 0} items reemplazados`);
      agregarLog('=== SINCRONIZACIÓN COMPLETADA ===');
    } catch (error) {
      agregarLog(`❌ Error: ${error.message}`);
    } finally {
      setSincronizandoIva(false);
    }
  };

  const pedirConfirmacionSync = (tipo) => {
    setConfirmSyncTipo(tipo);
  };

  const confirmarSync = () => {
    const tipo = confirmSyncTipo;
    setConfirmSyncTipo(null);
    if (tipo === 'todo') sincronizarTodo();
    if (tipo === 'iva') sincronizarIva();
  };

  const abrirModalLimpieza = (tipo) => {
    // Palabras fijas para cada tipo de limpieza
    const palabrasPorTipo = {
      'rebate': ['LIMPIAR', 'REBATE', 'ELIMINAR', 'MASIVO', 'TODOS'],
      'web-transferencia': ['LIMPIAR', 'TRANSFERENCIA', 'ELIMINAR', 'MASIVO', 'TODOS']
    };

    const palabras = palabrasPorTipo[tipo];
    const palabraAleatoria = palabras[Math.floor(Math.random() * palabras.length)];

    setTipoLimpieza(tipo);
    setPalabraObjetivo(palabraAleatoria);
    setPalabraVerificacion('');
    setMostrarModalLimpieza(true);
  };

  const confirmarLimpieza = async () => {
    // Verificar palabra
    if (palabraVerificacion.toUpperCase() !== palabraObjetivo.toUpperCase()) {
      showToast('La palabra de verificación no coincide', 'error');
      return;
    }

    try {
      const endpoint = tipoLimpieza === 'rebate'
        ? '/productos/limpiar-rebate'
        : '/productos/limpiar-web-transferencia';

      const response = await api.post(endpoint, {});

      showToast(`${response.data.mensaje}. Productos actualizados: ${response.data.productos_actualizados}`);

      // Cerrar modal
      setMostrarModalLimpieza(false);
      setTipoLimpieza('');
      setPalabraVerificacion('');
      setPalabraObjetivo('');
    } catch (error) {
      console.error('Error:', error);
      showToast('Error al realizar la limpieza', 'error');
    }
  };


  return (
    <div className={`${styles.container} ${phone.fields}`}>
      <h1 className={styles.title}>Panel de Administración</h1>

      {/* Tabs */}
      <div className={styles.tabs}>
        <button
          className={`${styles.tab} ${tabActiva === 'general' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('general')}
        >
          General
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'empresas' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('empresas')}
        >
          Empresas
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'comisiones' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('comisiones')}
        >
          Comisiones
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'subcategorias' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('subcategorias')}
        >
          Subcategorías
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'constantes' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('constantes')}
        >
          Constantes Pricing
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'borrado-clasica' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('borrado-clasica')}
        >
          Borrado Clásica
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'tiendas' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('tiendas')}
        >
          Tiendas Oficiales
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'marcas-visibles' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('marcas-visibles')}
        >
          Marcas sin stock
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'permisos' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('permisos')}
        >
          Usuarios
        </button>
        <button
          className={`${styles.tab} ${tabActiva === 'roles' ? styles.tabActive : ''}`}
          onClick={() => setTabActiva('roles')}
        >
          Roles
        </button>
        {puedeMail && (
          <button
            className={`${styles.tab} ${tabActiva === 'mail' ? styles.tabActive : ''}`}
            onClick={() => setTabActiva('mail')}
          >
            Mail
          </button>
        )}
        {puedeGbpWs && (
          <button
            className={`${styles.tab} ${tabActiva === 'gbp-ws' ? styles.tabActive : ''}`}
            onClick={() => setTabActiva('gbp-ws')}
          >
            Usuarios GBP
          </button>
        )}
      </div>

      {tabActiva === 'general' && (
        <>
      {/* Sección Sincronización */}
      <div className={styles.section}>
        <h2 className={styles.sectionTitle}>Sincronización de Datos</h2>
        <p className={styles.description}>
          Sincroniza productos del ERP, publicaciones de Mercado Libre, ofertas desde Google Sheets y recalcula markups.
        </p>
        
        <div className={styles.syncButtonRow}>
          <button
            onClick={() => pedirConfirmacionSync('todo')}
            disabled={sincronizando || sincronizandoIva}
            className={styles.syncButton}
          >
            {sincronizando ? (
              <Loader2 size={16} className={styles.spin} aria-hidden="true" />
            ) : (
              <RefreshCw size={16} aria-hidden="true" />
            )}
            {sincronizando ? 'Sincronizando...' : 'Sincronizar Todo'}
          </button>

          <button
            onClick={() => pedirConfirmacionSync('iva')}
            disabled={sincronizando || sincronizandoIva}
            className={styles.syncButton}
          >
            {sincronizandoIva ? (
              <Loader2 size={16} className={styles.spin} aria-hidden="true" />
            ) : (
              <RefreshCw size={16} aria-hidden="true" />
            )}
            {sincronizandoIva ? 'Sincronizando...' : 'Sincronizar IVA'}
          </button>
        </div>

        {confirmSyncTipo && (
          <ModalTesla
            isOpen={!!confirmSyncTipo}
            onClose={() => setConfirmSyncTipo(null)}
            title={
              confirmSyncTipo === 'todo'
                ? 'Confirmar sincronización completa'
                : 'Confirmar sincronización de IVA'
            }
            size="sm"
            footer={
              <ModalFooterButtons
                onCancel={() => setConfirmSyncTipo(null)}
                onConfirm={confirmarSync}
                confirmText="Sincronizar"
                cancelText="Cancelar"
              />
            }
          >
            <p className={styles.confirmSyncMessage}>
              {confirmSyncTipo === 'todo'
                ? '¿Sincronizar todos los datos? Esto puede tardar varios minutos.'
                : '¿Sincronizar impuestos (IVA) desde el ERP?'}
            </p>
          </ModalTesla>
        )}

        {logSync.length > 0 && (
          <div className={styles.logContainer}>
            <h3>Log de Sincronización</h3>
            <div className={styles.log}>
              {logSync.map((msg, i) => (
                <div key={i} className={styles.logLine}>{msg}</div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Sección Tipo de Cambio */}
      <div className={styles.section}>
        <h2 className={styles.sectionTitle}>Tipo de Cambio</h2>
        {tipoCambio ? (
          <div className={styles.infoGrid}>
            <div className={styles.infoCard}>
              <div className={styles.infoLabel}>USD Compra</div>
              <div className={styles.infoValue}>${tipoCambio.compra}</div>
            </div>
            <div className={styles.infoCard}>
              <div className={styles.infoLabel}>USD Venta</div>
              <div className={styles.infoValue}>${tipoCambio.venta}</div>
            </div>
            <div className={styles.infoCard}>
              <div className={styles.infoLabel}>Fuente</div>
              <div className={styles.infoValue} style={{ fontSize: '16px' }}>
                BNA - {tipoCambio.fecha.split('-').reverse().join('/')}
              </div>
            </div>
          </div>
        ) : (
          <p>Cargando...</p>
        )}
      </div>

	  {/* Sección Limpieza Masiva */}
	  {puedeLimpiezaMasiva && (
	  	<div className={styles.section}>
	  	  <h2 className={styles.sectionTitle}>Limpieza Masiva de Precios</h2>
	  	  <p className={styles.description}>
	  	    Desactiva rebate o web transferencia en todos los productos.
	  	  </p>
	  	  
	  	  <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap' }}>
	  	    <button
	  	      onClick={() => abrirModalLimpieza('rebate')}
	  	      className="btn-tesla outline-subtle-danger sm"
	  	    >
	  	      <Eraser size={16} aria-hidden="true" /> Limpiar Rebate
	  	    </button>

	  	    <button
	  	      onClick={() => abrirModalLimpieza('web-transferencia')}
	  	      className="btn-tesla outline-subtle-warning sm"
	  	    >
	  	      <Eraser size={16} aria-hidden="true" /> Limpiar Web Transferencia
	  	    </button>
	  	  </div>
	  	</div>
	  )}
      </>
      )}

      {tabActiva === 'empresas' && (
        <PanelEmpresas />
      )}

      {tabActiva === 'comisiones' && (
        <PanelComisiones />
      )}

      {tabActiva === 'subcategorias' && (
        <PanelSubcategorias />
      )}

      {tabActiva === 'constantes' && (
        <PanelConstantesPricing />
      )}

      {tabActiva === 'borrado-clasica' && <ClasicaAutoDeletePanel initialSearch={enlace.get('buscar') ?? ''} />}

      {tabActiva === 'tiendas' && (
        <PanelTiendasOficiales />
      )}

      {tabActiva === 'marcas-visibles' && (
        <PanelMarcasVisibles />
      )}

      {tabActiva === 'permisos' && (
        <PanelPermisos />
      )}

      {tabActiva === 'roles' && (
        <PanelRoles />
      )}

      {tabActiva === 'mail' && puedeMail && (
        <>
          <PanelMailDominios />
          <PanelMailBuzones />
          <PanelMailFirmas />
        </>
      )}

      {tabActiva === 'gbp-ws' && puedeGbpWs && <PanelGbpWsVendedores />}

      {/* Modal de confirmación de limpieza */}
      {mostrarModalLimpieza && (
        <div className={styles.modalOverlay}>
          <div className={styles.modalContent}>
            <h2 className={styles.modalTitle}>Confirmar Limpieza Masiva</h2>

            <div className={styles.modalInfo}>
              <p><strong>Accion:</strong> {tipoLimpieza === 'rebate' ? 'Limpiar Rebate' : 'Limpiar Web Transferencia'}</p>
              <p><strong>Afectará:</strong> TODOS los productos</p>
              <p style={{ color: '#dc2626', fontWeight: 'bold' }}>
                Esta acción {tipoLimpieza === 'rebate' ? 'desactivará el rebate' : 'desactivará la web transferencia'} en todos los productos de la base de datos.
              </p>
            </div>

            <div className={styles.modalWarning}>
              <p>Para confirmar, escribe la siguiente palabra:</p>
              <p className={styles.modalWord}>{palabraObjetivo}</p>
            </div>

            <div className={styles.modalField}>
              <label>Palabra de verificación:</label>
              <input
                type="text"
                value={palabraVerificacion}
                onChange={(e) => setPalabraVerificacion(e.target.value)}
                placeholder="Escribe la palabra aquí"
                className={styles.modalInput}
                autoFocus
              />
            </div>

            <div className={styles.modalActions}>
              <button
                onClick={() => {
                  setMostrarModalLimpieza(false);
                  setTipoLimpieza('');
                  setPalabraVerificacion('');
                  setPalabraObjetivo('');
                }}
                className={styles.modalBtnCancel}
              >
                Cancelar
              </button>
              <button
                onClick={confirmarLimpieza}
                className={styles.modalBtnConfirm}
              >
                Confirmar Limpieza
              </button>
            </div>
          </div>
        </div>
      )}

      <Toast toast={toast} onClose={hideToast} />
    </div>
  );
}
