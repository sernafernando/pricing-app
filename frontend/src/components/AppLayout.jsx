import { useState, useEffect, useCallback } from 'react';
import { Outlet, useNavigate } from 'react-router-dom';
import Sidebar from './Sidebar';
import TopBar from './TopBar';
import WhatsappWindow from './whatsappVentana/WhatsappWindow';
import AlertBanner, { AlertBannerContainer } from './AlertBanner';
import { SSEProvider } from '../contexts/SSEContext';
import { useSSEChannel } from '../hooks/useSSEChannel';
import { useSSE } from '../contexts/SSEContext';
import { useAuthStore } from '../store/authStore';
import { usePermisos } from '../contexts/PermisosContext';
import { nextPedidoOpenNonce } from '../hooks/useRecepcionDeposito';
import useSidePanelCatalogCapture from '../hooks/useSidePanelCatalogCapture';
import api from '../services/api';
import styles from './AppLayout.module.css';

// ponytail: this file is 320+ lines (layout + alert rotation + Compras
// banner stack) and already violates the ~200-line component-size
// convention. Split is a move-only refactor; not bundled with this
// consume-or-clear / banner Ver-X patch. Tracked in docs/tech-debt-ledger.md.

const COMPRAS_ALERT_TIPOS = new Set([
  'compras.factura_cargada',
  'compras.faltantes',
  'compras.faltantes_resuelto',
]);

const variantForComprasTipo = (tipo) => {
  if (tipo === 'compras.faltantes') return 'warning';
  if (tipo === 'compras.faltantes_resuelto') return 'success';
  return 'info';
};

const deepLinkForCompras = (notif) => {
  if (notif?.codigo_producto) return notif.codigo_producto;
  const pedidoId = notif?.item_id;
  if (!pedidoId) return '/administracion/compras?tab=pedidos';
  const open = nextPedidoOpenNonce();
  if (notif.tipo === 'compras.faltantes') {
    return `/administracion/compras?tab=pedidos&pedido=${pedidoId}&focus=observaciones&open=${open}`;
  }
  return `/administracion/compras?tab=pedidos&pedido=${pedidoId}&open=${open}`;
};

/**
 * AppLayout wraps children with SSEProvider.
 * AppLayoutInner uses SSE hooks (must be inside SSEProvider).
 */
export default function AppLayout() {
  return (
    <SSEProvider>
      <AppLayoutInner />
    </SSEProvider>
  );
}

function AppLayoutInner() {
  // Sincronizar estado del sidebar para ajustar el layout
  const [sidebarExpanded, setSidebarExpanded] = useState(() => {
    const saved = localStorage.getItem('sidebarPinned');
    return saved === null ? true : saved === 'true';
  });

  // Estado para sidebar mobile (independiente del estado desktop)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const user = useAuthStore((state) => state.user);
  const navigate = useNavigate();
  // The browser extension's side panel hands its catalog sellers captures to this page, which holds the session.
  useSidePanelCatalogCapture();

  // Brand-only users (every permission lives under the dashboard_tplink.*
  // namespace) get a focused, chrome-free view: no sidebar. SUPERADMIN and
  // users still loading permissions keep the full layout.
  const { permisos, rol, tienePermiso } = usePermisos();
  // The bell, its pop-ups and the Notificaciones page have their own permission (owner 21/12, TP-Link role).
  const veNotificaciones = tienePermiso('notificaciones.ver');
  const isBrandOnly = rol !== 'SUPERADMIN'
    && permisos.length > 0
    && permisos.every((codigo) => codigo.startsWith('dashboard_tplink.'));

  const [todasLasAlertas, setTodasLasAlertas] = useState([]);
  const [alertasVisibles, setAlertasVisibles] = useState([]);
  const [indiceRotacion, setIndiceRotacion] = useState(0);
  const [maxAlertasVisibles, setMaxAlertasVisibles] = useState(1);
  const [comprasAlertas, setComprasAlertas] = useState([]);

  const { isDegraded } = useSSE();

  const cargarAlertasActivas = useCallback(async () => {
    try {
      const response = await api.get('/alertas/activas');
      setTodasLasAlertas(response.data);
      setIndiceRotacion(0); // Reset rotación cuando se cargan nuevas alertas
    } catch (error) {
      console.error('Error al cargar alertas activas:', error);
    }
  }, []);

  const cargarConfiguracion = useCallback(async () => {
    try {
      const response = await api.get('/alertas/configuracion');
      setMaxAlertasVisibles(response.data.max_alertas_visibles);
    } catch (error) {
      console.error('Error al cargar configuración de alertas:', error);
    }
  }, []);

  const cargarComprasAlertas = useCallback(async () => {
    if (!veNotificaciones) {
      setComprasAlertas([]);
      return;
    }
    try {
      const response = await api.get('/notificaciones', {
        params: { solo_no_leidas: true, familia: 'compras', limit: 50 },
      });
      const rows = Array.isArray(response.data) ? response.data : [];
      setComprasAlertas(rows.filter((n) => (
        COMPRAS_ALERT_TIPOS.has(n.tipo) && n.estado !== 'DESCARTADA'
      )));
    } catch {
      setComprasAlertas([]);
    }
  }, [veNotificaciones]);

  const reloadAlertas = useCallback(() => {
    cargarAlertasActivas();
    cargarConfiguracion();
    cargarComprasAlertas();
  }, [cargarAlertasActivas, cargarConfiguracion, cargarComprasAlertas]);

  // Initial load (depend on user.id — identity, not object identity)
  useEffect(() => {
    if (user) {
      reloadAlertas();
    }
  }, [user?.id, reloadAlertas]);

  // SSE-driven reload: instant alert updates
  useSSEChannel('alertas:updated', reloadAlertas, { onOpen: reloadAlertas });
  useSSEChannel('notificaciones:updated', cargarComprasAlertas);

  // Fallback polling: re-activate 300s polling when SSE is degraded
  useEffect(() => {
    if (!user || !isDegraded()) return;

    const interval = setInterval(reloadAlertas, 300000);
    return () => clearInterval(interval);
  }, [user?.id, isDegraded, reloadAlertas]);

  // Sistema de rotación de alertas
  useEffect(() => {
    if (todasLasAlertas.length === 0) {
      setAlertasVisibles((prev) => (prev.length === 0 ? prev : []));
      return;
    }

    // Separar alertas sticky (duración 0) de rotativas (duración > 0)
    // Backend ya las envía ordenadas por prioridad DESC
    const alertasSticky = todasLasAlertas.filter(a => a.duracion_segundos === 0);
    const alertasRotativas = todasLasAlertas.filter(a => a.duracion_segundos > 0);

    // Calcular cuántos slots quedan para alertas rotativas
    const slotsParaRotativas = Math.max(0, maxAlertasVisibles - alertasSticky.length);

    // Si no hay alertas rotativas, solo mostrar sticky (ya están ordenadas por prioridad)
    if (alertasRotativas.length === 0) {
      setAlertasVisibles(alertasSticky.slice(0, maxAlertasVisibles));
      return;
    }

    // Mostrar alertas rotativas según índice actual
    // No mostrar más alertas de las que existen (evita duplicados)
    const cantidadAMostrar = Math.min(slotsParaRotativas, alertasRotativas.length);
    const rotativasVisibles = [];
    for (let i = 0; i < cantidadAMostrar; i++) {
      const index = (indiceRotacion + i) % alertasRotativas.length;
      rotativasVisibles.push(alertasRotativas[index]);
    }
    
    // Orden final: sticky arriba (mayor prioridad), rotativas abajo
    const alertasAMostrar = [...alertasSticky, ...rotativasVisibles];
    setAlertasVisibles(alertasAMostrar);

    // Si hay más rotativas que slots, configurar rotación (this is NOT polling — it rotates already-loaded alerts)
    if (alertasRotativas.length > slotsParaRotativas) {
      // Obtener duración de la PRIMERA alerta rotativa visible
      const duracionActual = rotativasVisibles[0]?.duracion_segundos || 5;

      // Rotar a la siguiente rotativa después de su duración
      const rotacionInterval = setInterval(() => {
        setIndiceRotacion(prev => (prev + 1) % alertasRotativas.length);
      }, duracionActual * 1000);

      return () => clearInterval(rotacionInterval);
    }
    // Si hay menos o igual rotativas que slots, no rotar (mostrar todas)
  }, [todasLasAlertas, indiceRotacion, maxAlertasVisibles]);

  const handleCerrarAlerta = async (alertaId) => {
    try {
      await api.post(`/alertas/${alertaId}/cerrar`);
      // Remover de la lista completa
      setTodasLasAlertas(prev => prev.filter(a => a.id !== alertaId));
    } catch (error) {
      console.error('Error al cerrar alerta:', error);
    }
  };

  const comprasCap = Number(maxAlertasVisibles) > 0 ? Number(maxAlertasVisibles) : 1;
  const comprasVisibles = comprasAlertas.slice(0, comprasCap);
  const comprasOcultas = Math.max(0, comprasAlertas.length - comprasVisibles.length);

  const handleOkComprasAlerta = async (notifId) => {
    try {
      await api.patch(`/notificaciones/${notifId}/ok`);
      setComprasAlertas((prev) => prev.filter((n) => n.id !== notifId));
    } catch {
      // Keep banner; next SSE/list refresh will reconcile.
    }
  };

  const handleSnoozeComprasAlerta = async (notifId) => {
    try {
      await api.patch(`/notificaciones/${notifId}/snooze`);
      setComprasAlertas((prev) => prev.filter((n) => n.id !== notifId));
    } catch {
      // Keep banner; next SSE/list refresh will reconcile.
    }
  };

  // Stale faltantes (pedido already controlado/resolved) accept /ok; active ones 409 → snooze.
  const handleDismissFaltantesAlerta = async (notifId) => {
    try {
      await api.patch(`/notificaciones/${notifId}/ok`);
      setComprasAlertas((prev) => prev.filter((n) => n.id !== notifId));
    } catch (err) {
      if (err?.response?.status === 409) {
        await handleSnoozeComprasAlerta(notifId);
        return;
      }
      // Keep banner; next SSE/list refresh will reconcile.
    }
  };

  // Escuchar cambios en localStorage para sincronizar
  useEffect(() => {
    const handleStorageChange = () => {
      const saved = localStorage.getItem('sidebarPinned');
      setSidebarExpanded(saved === 'true');
    };

    // 'storage' event se dispara automáticamente entre tabs
    window.addEventListener('storage', handleStorageChange);
    
    // Para cambios en la MISMA tab, usar custom event
    const handleCustomChange = (e) => {
      if (e.detail && e.detail.key === 'sidebarPinned') {
        setSidebarExpanded(e.detail.value === 'true');
      }
    };
    
    window.addEventListener('sidebarChange', handleCustomChange);

    return () => {
      window.removeEventListener('storage', handleStorageChange);
      window.removeEventListener('sidebarChange', handleCustomChange);
    };
  }, []);

  return (
    <div className={styles.appLayout}>
      {!isBrandOnly && (
        <Sidebar
          mobileOpen={mobileMenuOpen}
          onMobileClose={() => setMobileMenuOpen(false)}
        />
      )}

      <div
        className={styles.mainWrapper}
        data-sidebar-expanded={sidebarExpanded}
        data-sidebar-hidden={isBrandOnly}
      >
        <TopBar
          sidebarExpanded={sidebarExpanded}
          sidebarHidden={isBrandOnly}
          onMobileMenuToggle={() => setMobileMenuOpen(!mobileMenuOpen)}
        />
        
        {/* Alert Banners - Sistema de rotación */}
        <AlertBannerContainer sidebarExpanded={sidebarExpanded} sidebarHidden={isBrandOnly}>
          {comprasVisibles.map((notif) => {
            const isFaltantes = notif.tipo === 'compras.faltantes';
            return (
            <AlertBanner
              key={`compras-${notif.id}`}
              id={`compras-${notif.id}`}
              variant={variantForComprasTipo(notif.tipo)}
              message={notif.mensaje}
              action={{
                label: 'Ver',
                onClick: async () => {
                  if (!isFaltantes) {
                    await handleOkComprasAlerta(notif.id);
                  }
                  navigate(deepLinkForCompras(notif));
                },
              }}
              secondaryAction={isFaltantes ? {
                label: 'Posponer',
                onClick: () => handleSnoozeComprasAlerta(notif.id),
              } : null}
              dismissible
              persistent
              onDismiss={
                isFaltantes
                  ? () => handleDismissFaltantesAlerta(notif.id)
                  : () => handleOkComprasAlerta(notif.id)
              }
            />
            );
          })}
          {comprasOcultas > 0 && (
            <p className={styles.comprasOverflow}>+{comprasOcultas} más</p>
          )}
          {alertasVisibles.map((alerta) => (
            <AlertBanner
              key={alerta.id}
              id={`alerta-${alerta.id}`}
              variant={alerta.variant}
              message={alerta.mensaje}
              action={alerta.action_label && alerta.action_url ? {
                label: alerta.action_label,
                onClick: () => window.location.href = alerta.action_url
              } : null}
              dismissible={alerta.dismissible}
              persistent={alerta.persistent}
              onDismiss={() => handleCerrarAlerta(alerta.id)}
            />
          ))}
        </AlertBannerContainer>
        
        <main className={styles.mainContent}>
          <Outlet />
        </main>
      </div>
      <WhatsappWindow />
    </div>
  );
}
