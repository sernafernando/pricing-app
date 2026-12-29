import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { lazy, Suspense, useEffect, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useAuthStore } from './store/authStore';
import { useMailComposeStore } from './store/mailComposeStore';
import { ThemeProvider } from './contexts/ThemeContext';
import { PermisosProvider } from './contexts/PermisosContext';
import Login from './pages/Login';
import AppLayout from './components/AppLayout';
import ProtectedRoute from './components/ProtectedRoute';
import ErrorBoundary from './components/ErrorBoundary';
import ModalCalculadora from './components/ModalCalculadora';
import { estaOculta } from './registry/pantallasOcultas';
import SmartRedirect from './components/SmartRedirect';
import PwaUpdatePrompt from './components/PwaUpdatePrompt';
import FichajeMobile from './pages/FichajeMobile';
import PwaApp from './components/PwaApp';
import { PWA_LOGIN_FICHAJE } from './pwaApps';
import './styles/design-tokens.css';
import './styles/components.css';
import './styles/buttons-tesla.css';
import './styles/modals-tesla.css';
import './styles/table-tesla.css';
import './styles/theme.css';

// --- lazy page components (code-split into assets/lazy/) ---
const Productos = lazy(() => import('./pages/Productos'));
const Tienda = lazy(() => import('./pages/Tienda'));
const Admin = lazy(() => import('./pages/Admin'));
const UltimosCambios = lazy(() => import('./pages/UltimosCambios'));
const Novedades = lazy(() => import('./pages/Novedades'));
const Ayuda = lazy(() => import('./pages/Ayuda'));
const PreciosListas = lazy(() => import('./pages/PreciosListas'));
const GestionPM = lazy(() => import('./pages/GestionPM'));
const McpAutorizar = lazy(() => import('./pages/McpAutorizar'));
const MisSubPMs = lazy(() => import('./pages/MisSubPMs'));
const GestionAlertas = lazy(() => import('./pages/GestionAlertas'));
const Banlist = lazy(() => import('./pages/Banlist'));
const ItemsSinMLA = lazy(() => import('./pages/ItemsSinMLA'));
const DashboardTPLink = lazy(() => import('./pages/DashboardTPLink'));
const CargasPdf = lazy(() => import('./pages/CargasPdf'));
const VendedoresExcluidos = lazy(() => import('./pages/VendedoresExcluidos'));
// The old GBP-synced dashboard, back until the PDF operations screen is complete (ODD vpf-operaciones S4).
const DashboardVentasFuera = lazy(() => import('./pages/DashboardVentasFuera'));
const VentaFueraPedidos = lazy(() => import('./pages/VentaFueraPedidos'));
const VentasFueraOperaciones = lazy(() => import('./pages/VentasFueraOperaciones'));
const DashboardTiendaNube = lazy(() => import('./pages/DashboardTiendaNube'));
const VinculacionesTN = lazy(() => import('./pages/VinculacionesTN'));
const Calculos = lazy(() => import('./pages/Calculos'));
const TestStatsDinamicos = lazy(() => import('./pages/TestStatsDinamicos'));
const Notificaciones = lazy(() => import('./pages/Notificaciones'));
const SeriarProductos = lazy(() => import('./pages/SeriarProductos'));
const PedidosPreparacion = lazy(() => import('./pages/PedidosPreparacion'));
const Produccion = lazy(() => import('./pages/Produccion'));
const Prearmado = lazy(() => import('./pages/Prearmado'));
const PrearmadasDisponibles = lazy(() => import('./pages/PrearmadasDisponibles'));
const Clientes = lazy(() => import('./pages/Clientes'));
const Tareas = lazy(() => import('./pages/Tareas'));
const WhatsappNumeros = lazy(() => import('./pages/WhatsappNumeros'));
const OdooCalendario = lazy(() => import('./pages/OdooCalendario'));
const WhatsappEstado = lazy(() => import('./pages/WhatsappEstado'));
const WhatsappBandeja = lazy(() => import('./pages/WhatsappBandeja'));
const MailBandeja = lazy(() => import('./pages/MailBandeja'));
const ComposeWindow = lazy(() => import('./components/mail/ComposeWindow'));
const Llamadas = lazy(() => import('./pages/Llamadas'));
const CrmMiDia = lazy(() => import('./pages/CrmMiDia'));
const CrmEquipo = lazy(() => import('./pages/CrmEquipo'));
const CrmOportunidades = lazy(() => import('./pages/CrmOportunidades'));
const CrmPipelineMetricas = lazy(() => import('./pages/CrmPipelineMetricas'));
const CrmEtapas = lazy(() => import('./pages/CrmEtapas'));
const Mercado = lazy(() => import('./pages/Mercado'));
const TurboRouting = lazy(() => import('./pages/TurboRouting'));
const CuentasCorrientes = lazy(() => import('./pages/CuentasCorrientes'));
const ConfigOperaciones = lazy(() => import('./pages/ConfigOperaciones'));
const Rma = lazy(() => import('./pages/Rma'));
const ControlDeposito = lazy(() => import('./pages/ControlDeposito'));
const ClaimsDashboard = lazy(() => import('./pages/ClaimsDashboard'));
const MLQuestions = lazy(() => import('./pages/MLQuestions'));
const VentasML = lazy(() => import('./pages/VentasML'));
const MetricasML = lazy(() => import('./pages/MetricasML'));
const MlAds = lazy(() => import('./pages/MlAds'));
const ApiDocs = lazy(() => import('./pages/ApiDocs'));
const AccionesIa = lazy(() => import('./pages/AccionesIa'));
const SellIn = lazy(() => import('./pages/SellIn'));
const TacticalNuevo = lazy(() => import('./pages/TacticalNuevo'));
const PublicacionesML = lazy(() => import('./pages/PublicacionesML'));
const AbmProductos = lazy(() => import('./pages/AbmProductos'));
const GestionFull = lazy(() => import('./pages/GestionFull'));
const ConsultasRanking = lazy(() => import('./pages/ConsultasRanking'));
const Traza = lazy(() => import('./pages/Traza'));
const FreeShippingAlerts = lazy(() => import('./pages/FreeShippingAlerts'));
const RepairControl = lazy(() => import('./pages/RepairControl'));
const SeguimientoEnvios = lazy(() => import('./pages/SeguimientoEnvios'));
const Empleados = lazy(() => import('./pages/Empleados'));
const RRHHPresentismo = lazy(() => import('./pages/RRHHPresentismo'));
const RRHHSanciones = lazy(() => import('./pages/RRHHSanciones'));
const RRHHVacaciones = lazy(() => import('./pages/RRHHVacaciones'));
const RRHHCuentaCorriente = lazy(() => import('./pages/RRHHCuentaCorriente'));
const RRHHHorarios = lazy(() => import('./pages/RRHHHorarios'));
const RRHHSueldos = lazy(() => import('./pages/RRHHSueldos'));
const RRHHHorasExtras = lazy(() => import('./pages/RRHHHorasExtras'));
const RRHHReportes = lazy(() => import('./pages/RRHHReportes'));
const RRHHCumpleanos = lazy(() => import('./pages/RRHHCumpleanos'));
const Inicio = lazy(() => import('./pages/Inicio'));
const Tickets = lazy(() => import('./pages/Tickets'));
const ReescribirLH = lazy(() => import('./pages/ReescribirLH'));
const TicketsAdmin = lazy(() => import('./pages/TicketsAdmin'));
const TriageEjemplos = lazy(() => import('./pages/TriageEjemplos'));
const AdministracionProveedores = lazy(() => import('./pages/AdministracionProveedores'));
const AdministracionBancos = lazy(() => import('./pages/AdministracionBancos'));
const AdministracionImpuestos = lazy(() => import('./pages/AdministracionImpuestos'));
const AdministracionCaja = lazy(() => import('./pages/AdministracionCaja'));
const AdministracionCompras = lazy(() => import('./pages/AdministracionCompras'));
const ComprasNuevas = lazy(() => import('./pages/ComprasNuevas'));
const AdministracionPerfilesMedidas = lazy(() => import('./pages/AdministracionPerfilesMedidas'));
const DocumentDesigner = lazy(() => import('./pages/DocumentDesigner'));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 30_000, // 30 s — avoids redundant refetches on tab switches
    },
  },
});

function PrivateRoute({ children }) {
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);
  return isAuthenticated ? children : <Navigate to="/login" />;
}

// The stock audit is Métricas ML's page with the audit view locked (owner 21/12). A component of its own, not the
// same element type as /metricas-ml, so moving between the two remounts the page instead of reusing its state.
function AuditoriaStock() {
  return <MetricasML vistaFija="auditoria" />;
}

// The old ML dashboard is now the board's ML view (vpf-pdf-metricas L26). Its params (?tab=...) mean nothing there.
function DashboardMetricasMlRedirect() {
  return <Navigate to="/metricas-ml?canal=ml" replace />;
}

// --- uniform wrap: ErrorBoundary outside Suspense (matches DocumentDesigner's shape) ---
const routeFallback = (
  <div style={{ padding: '2rem', color: 'var(--cf-text-secondary)' }}>Cargando...</div>
);

// eslint-disable-next-line no-unused-vars -- Component is used as the JSX tag below
function lazyElement(Component) {
  return (
    <ErrorBoundary>
      <Suspense fallback={routeFallback}>
        <Component />
      </Suspense>
    </ErrorBoundary>
  );
}

// --- config: one entry per protected route (path preserved exactly) ---
const protectedRoutes = [
  { path: '/productos', component: Productos, permiso: 'productos.ver' },
  { path: '/tienda', component: Tienda, permiso: 'productos.ver_tienda' },
  // tn-vinculaciones S3/S4: TN variant ↔ item links per state; corrections and the pilot check their own permission.
  { path: '/tienda-nube/vinculaciones', component: VinculacionesTN, permiso: 'tn.vinculaciones.ver' },
  { path: '/precios-listas', component: PreciosListas, permiso: 'productos.ver' },
  { path: '/sell-in', component: SellIn, permiso: 'sell_in.ver' },
  { path: '/sell-in/tactical/nuevo', component: TacticalNuevo, permiso: 'sell_in.ver' },
  { path: '/ultimos-cambios', component: UltimosCambios, permiso: 'productos.ver_auditoria' },
  // Feature announcements and the help manual: each has its own permission (owner 21/12).
  { path: '/novedades', component: Novedades, permiso: 'novedades.ver' },
  { path: '/ayuda', component: Ayuda, permiso: 'ayuda.ver' },
  { path: '/admin', component: Admin, permiso: 'admin.ver_panel' },
  { path: '/gestion-pm', component: GestionPM, permiso: 'admin.gestionar_pms' },
  { path: '/api-docs', component: ApiDocs, permiso: 'admin.ver_api_docs' },
  // MCP write audit + undo + AI write switch (mcp.escribir, ADMIN only by default).
  { path: '/acciones-ia', component: AccionesIa, permiso: 'mcp.escribir' },
  // No permiso: visibility is data-scoped (titular of ≥1 marca/categoria pair),
  // not permission-gated — see design decision D3 in sub-pm-scope-marcas.
  { path: '/mis-sub-pms', component: MisSubPMs },
  { path: '/gestion/alertas', component: GestionAlertas, permiso: 'alertas.gestionar' },
  { path: '/mla-banlist', component: Banlist, permiso: 'admin.gestionar_mla_banlist' },
  // ODD vpf-pdf-metricas L26 (A): the old ML dashboard's URL opens the board's ML view. Its permission stays (screen
  // catalog, SmartRedirect); /metricas-ml then gates the channel as always.
  { path: '/dashboard-metricas-ml', component: DashboardMetricasMlRedirect, permiso: 'ventas_ml.ver_dashboard' },
  // ODD vpf-metricas-canal-fe (S5): ML metrics or the PDF ventas por fuera; the page gates each canal.
  // vpf-pdf-metricas L26 A: ventas_ml.ver_dashboard too, the old ML dashboard's (its URL redirects to canal=ml).
  // The stock audit's permission alone still opens it: an old link to the audit there goes to /auditoria-stock.
  { path: '/metricas-ml', component: MetricasML, permisos: ['ml_metricas.ver', 'ventas_ml.ver_dashboard', 'ventas_fuera.ver_metricas_pdf', 'ml_publicaciones.ver_auditoria_stock'] },
  // The stock audit: its own sidebar entry and permission, the Métricas page with the audit view (S5).
  { path: '/auditoria-stock', component: AuditoriaStock, permiso: 'ml_publicaciones.ver_auditoria_stock' },
  { path: '/metricas-ml/cargas', component: CargasPdf, permisos: ['ventas_fuera.subir_pdf', 'ventas_fuera.ver_metricas_pdf'] },
  { path: '/gestion-full', component: GestionFull, permiso: 'gestion_full.ver' },
  // ML Ads, or only its Cupones tab with that tab's own permission (owner 21/12: "tp-link no carga nada").
  { path: '/ml-ads-aportes', component: MlAds, permisos: ['ml_ads.ver', 'ml_ads.ver_cupones'] },
  { path: '/dashboard-tplink', component: DashboardTPLink, permiso: 'dashboard_tplink.ver' },
  // The old dashboard's Admin tab, on its own route (S4); the page also asks for the ADMIN/SUPERADMIN role, as the tab did.
  { path: '/dashboard-ventas-fuera/vendedores-excluidos', component: VendedoresExcluidos, permiso: 'ventas_fuera.ver_dashboard' },
  { path: '/dashboard-ventas-fuera', component: DashboardVentasFuera, permiso: 'ventas_fuera.ver_dashboard' },
  // The entry of a venta por fuera in Pricing (odoo-migracion-plan P5): ADMIN only while Odoo is in homologation.
  { path: '/ventas-fuera-pedidos', component: VentaFueraPedidos, permiso: 'ventas_fuera.enter_orders' },
  { path: '/ventas-fuera-listado', component: VentasFueraOperaciones, permiso: 'ventas_fuera.ver_metricas_pdf' },
  { path: '/dashboard-tienda-nube', component: DashboardTiendaNube, permiso: 'ventas_tn.ver_dashboard' },
  { path: '/calculos', component: Calculos, permiso: 'reportes.ver_calculadora' },
  { path: '/items-sin-mla', component: ItemsSinMLA, permiso: 'admin.ver_items_sin_mla' },
  { path: '/test-stats-dinamicos', component: TestStatsDinamicos, permiso: 'admin.sincronizar' },
  // `ademas`: permissions required on top of the route's (all of them): every call this page makes asks
  // notificaciones.ver (owner 21/12), so without it the page would open on 403s.
  { path: '/notificaciones', component: Notificaciones, permiso: 'reportes.ver_notificaciones', ademas: ['notificaciones.ver'] },
  { path: '/seriar-productos', component: SeriarProductos, permiso: 'deposito.load_serials' },
  { path: '/pedidos-preparacion', component: PedidosPreparacion, permiso: 'ordenes.ver_preparacion' },
  { path: '/produccion', component: Produccion, permiso: 'produccion.ver_combos' },
  { path: '/prearmado', component: Prearmado, permiso: 'produccion.prearmar_combos' },
  { path: '/prearmadas-disponibles', component: PrearmadasDisponibles, permiso: 'produccion.ver_prearmadas_stats' },
  { path: '/clientes', component: Clientes, permiso: 'clientes.ver' },
  { path: '/tareas', component: Tareas, permiso: 'odoo.calendario_tareas' },
  { path: '/whatsapp', component: WhatsappBandeja, permiso: 'whatsapp.ver' },
  { path: '/mail', component: MailBandeja, permiso: 'mail.ver' },
  { path: '/crm/llamadas', component: Llamadas, permiso: 'clientes.ver_registro_llamadas' },
  { path: '/mercado', component: Mercado, permiso: 'nubimetrics.ver' },
  { path: '/whatsapp/numeros', component: WhatsappNumeros, permisos: ['whatsapp.vincular', 'whatsapp.config'] },
  // CRM D4b pipeline: your opportunities (crm.oportunidades; crm.ver_equipo sees every seller's) and its stages.
  { path: '/crm/oportunidades', component: CrmOportunidades, permiso: 'crm.oportunidades' },
  { path: '/crm/pipeline/metricas', component: CrmPipelineMetricas, permiso: 'crm.oportunidades' },
  { path: '/crm/etapas', component: CrmEtapas, permiso: 'crm.configurar_etapas' },
  { path: '/whatsapp/estado', component: WhatsappEstado, permiso: 'whatsapp.config' },
  // CRM D4a: the seller's calls and WhatsApp conversations of the day, to classify, and the manual counters.
  { path: '/crm/mi-dia', component: CrmMiDia, permisos: ['crm.cargar_actividad', 'crm.ver_equipo'] },
  { path: '/crm/equipo', component: CrmEquipo, permiso: 'crm.ver_equipo' },
  { path: '/turbo-routing', component: TurboRouting, permiso: 'ordenes.gestionar_turbo_routing' },
  { path: '/cuentas-corrientes', component: CuentasCorrientes, permiso: 'reportes.ver_cuentas_corrientes' },
  // Its own permission (owner 21/12); own Odoo events also need odoo.calendario_tareas.
  { path: '/calendario', component: OdooCalendario, permiso: 'calendario.ver' },
  { path: '/config-operaciones', component: ConfigOperaciones, permiso: 'envios_flex.config' },
  { path: '/rma', component: Rma, permiso: 'rma.ver' },
  { path: '/control-deposito', component: ControlDeposito, permiso: 'rma.control_deposito' },
  { path: '/claims', component: ClaimsDashboard, permiso: 'rma.ver' },
  { path: '/ml-preguntas', component: MLQuestions, permiso: 'ml_bot.ver' },
  { path: '/ml-ventas-listado', component: VentasML, permiso: 'ml_ops.ver' },
  // Productos' own permission or ml_ops.ver (S12f1): PRICING and VENTAS read it as they read Productos.
  { path: '/ml-publicaciones', component: PublicacionesML, permisos: ['productos.ver', 'ml_ops.ver'] },
  { path: '/abm-productos', component: AbmProductos, permiso: 'productos.ver' },
  { path: '/consultas/ranking', component: ConsultasRanking, permisos: ['consultas.ver_ranking', 'consultas.ver_mi_ranking'] },
  { path: '/traza', component: Traza, permiso: 'traza.ver' },
  { path: '/free-shipping-alerts', component: FreeShippingAlerts, permiso: 'alertas.ver_free_shipping' },
  { path: '/ml-repair-control', component: RepairControl, permiso: 'ml_ops.ver' },
  { path: '/seguimiento-envios', component: SeguimientoEnvios, permiso: 'seguimiento_envios.ver' },
  { path: '/rrhh/empleados', component: Empleados, permiso: 'rrhh.ver' },
  { path: '/rrhh/presentismo', component: RRHHPresentismo, permiso: 'rrhh.ver' },
  { path: '/rrhh/sanciones', component: RRHHSanciones, permiso: 'rrhh.ver' },
  { path: '/rrhh/vacaciones', component: RRHHVacaciones, permiso: 'rrhh.ver' },
  { path: '/rrhh/cuenta-corriente', component: RRHHCuentaCorriente, permiso: 'rrhh.ver' },
  { path: '/rrhh/horarios', component: RRHHHorarios, permiso: 'rrhh.ver' },
  { path: '/rrhh/sueldos', component: RRHHSueldos, permiso: 'rrhh.ver' },
  { path: '/rrhh/horas-extras', component: RRHHHorasExtras, permiso: 'rrhh.ver_horas_extras' },
  // Cumpleaños (owner, 2026-12-15): back as its own screen, with its own permission (owner 21/12).
  { path: '/cumpleanos', component: RRHHCumpleanos, permiso: 'cumpleanos.ver' },
  // Mis pendientes: its own permission (owner 21/12); each part also checks its own.
  { path: '/inicio', component: Inicio, permiso: 'pendientes.ver' },
  { path: '/rrhh/reportes', component: RRHHReportes, permiso: 'rrhh.ver' },
  // ── Administración (sector empresa) ────────────
  { path: '/administracion/proveedores', component: AdministracionProveedores, permiso: 'administracion.ver_proveedores' },
  { path: '/administracion/bancos', component: AdministracionBancos, permiso: 'administracion.ver_caja' },
  { path: '/administracion/impuestos', component: AdministracionImpuestos, permiso: 'administracion.ver_proveedores' },
  { path: '/administracion/caja', component: AdministracionCaja, permiso: 'administracion.ver_caja' },
  { path: '/perfiles-medidas', component: AdministracionPerfilesMedidas, permiso: 'admin.gestionar_tn_perfiles' },
  // The page hosts tabs owned by different areas (compras, tesorería, depósito).
  // Any tab-level permission grants access to the page; each tab still gates itself.
  {
    path: '/administracion/compras',
    component: AdministracionCompras,
    permisos: [
      'administracion.ver_ordenes_compra',
      'administracion.ver_cuentas_corrientes',
      'deposito.recibir_mercaderia',
      'tesoreria.gestionar_cheques',
      'administracion.eliminar_compras_basura',
    ],
  },
  // Only test purchases until the migration: each action asks for today's permission too.
  { path: '/administracion/compras-nuevas', component: ComprasNuevas, permiso: 'ventas_fuera.use_trial_products' },
  { path: '/tickets', component: Tickets, permiso: 'tickets.ver' },
  { path: '/etiquetas/reescribir-lh', component: ReescribirLH, permiso: 'etiquetas.reescribir_lh' },
  { path: '/tickets/admin', component: TicketsAdmin, permiso: 'tickets.admin' },
  { path: '/tickets/triage/ejemplos', component: TriageEjemplos, permiso: 'tickets.triage.ejemplos' },
  { path: '/document-designer', component: DocumentDesigner, permiso: 'documentos.disenar' },
];

// --- render helper: preserves the ProtectedRoute wrapping shape ---
function renderProtectedRoute({ path, component, permiso, permisos, ademas }) {
  // A hidden screen goes where one the user has no permission for goes (ProtectedRoute): the landing.
  const el = estaOculta(path) ? <Navigate to="/" replace /> : lazyElement(component);
  const guarded = (permiso || permisos)
    ? <ProtectedRoute permiso={permiso} permisos={ademas ?? permisos} requireAll={Boolean(ademas)}>{el}</ProtectedRoute>
    : el; // routes with no per-route permission rely on the outer AppLayout guard
  return <Route key={path} path={path} element={guarded} />;
}

function App() {
  const checkAuth = useAuthStore((state) => state.checkAuth);
  const token = useAuthStore((state) => state.token);
  const isAuthenticated = useAuthStore((state) => state.isAuthenticated);
  const composing = useMailComposeStore((state) => state.mail !== null);
  const [mostrarCalculadora, setMostrarCalculadora] = useState(false);

  useEffect(() => {
    if (token) {
      checkAuth();
    }
  }, [token, checkAuth]);

  useEffect(() => {
    const handleKeyDown = (e) => {
      // Ctrl+P o Cmd+P para abrir calculadora
      if ((e.ctrlKey || e.metaKey) && e.key === 'p' && isAuthenticated) {
        e.preventDefault();
        setMostrarCalculadora(true);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isAuthenticated]);

  return (
    <QueryClientProvider client={queryClient}>
    <ThemeProvider>
      <PwaUpdatePrompt />
      <PermisosProvider>
        <BrowserRouter
          future={{
            v7_startTransition: true,
            v7_relativeSplatPath: true
          }}
        >
          <PwaApp />
          <ModalCalculadora
            isOpen={mostrarCalculadora}
            onClose={() => setMostrarCalculadora(false)}
          />
          {/* The mail being written, over every page: outside the routes, so navigating never takes it away. */}
          {composing && lazyElement(ComposeWindow)}
          <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/fichaje" element={<FichajeMobile />} />
          {/* The same login inside the Fichaje app's scope (src/pwaApps.js), back to the clock-in screen. */}
          <Route path={PWA_LOGIN_FICHAJE} element={<Login destino="/fichaje" />} />
          <Route path="/" element={<ProtectedRoute><SmartRedirect /></ProtectedRoute>} />
          {/* OAuth consent for MCP clients (ChatGPT). Session required (the login returns here),
              no page permission: approving checks mcp.conectar and the page explains a 403. */}
          <Route path="/mcp/autorizar" element={<ProtectedRoute>{lazyElement(McpAutorizar)}</ProtectedRoute>} />
          <Route element={
            <ProtectedRoute>
              <AppLayout />
            </ProtectedRoute>
          }>
            {protectedRoutes.map(renderProtectedRoute)}
          </Route>
          </Routes>
        </BrowserRouter>
      </PermisosProvider>
    </ThemeProvider>
    </QueryClientProvider>
  );
}

export default App;
