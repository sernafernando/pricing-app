/**
 * Declarative catalog of the app's screens, for the Admin permission panels.
 *
 * Each entry: { path, label, section, permisos, scope, fullViewPermisos?, nota? }
 *   - permisos: any-of, exactly like App.jsx `protectedRoutes` (`permiso` or
 *     `permisos`). Empty = no per-route permission (any logged-in user).
 *   - scope:
 *       'permiso' -> the permission alone decides what the user sees.
 *       'data'    -> the backend also filters rows by the user's marca/categoría
 *                    pairs (backend/app/services/pm_scope.py): with the
 *                    permission but zero pairs the screen opens empty.
 *       'public'  -> no permission needed.
 *   - fullViewPermisos: for a 'data' screen whose bypass is NOT pm_scope's
 *     is_full_view (the ranking bypasses with consultas.ver_ranking only).
 *   - ademas: permissions required on top of `permisos`, all of them (App.jsx `ademas`).
 *   - vistas: sidebar items that open this screen with a query, e.g.
 *     "X" = /page?tab=x ({ label, query }).
 *
 * Labels and sections mirror Sidebar.jsx `menuSections`; routes outside the
 * sidebar live under "Otras". `screenCatalog.test.js` reads App.jsx and
 * Sidebar.jsx sources and fails on any drift.
 */

import { RUTAS_OCULTAS, estaOculta } from './pantallasOcultas';

export const OTRAS = 'Otras';

// Routes intentionally left out of the catalog (each must still exist in App.jsx).
// /test-stats-dinamicos: developer test page (TestStatsDinamicos.jsx), no sidebar
// entry; its permission (admin.sincronizar) shows as an extra of /admin (admin prefix).
// The hidden screens (pantallasOcultas.js): nobody can open them, whatever their permissions.
export const EXCLUDED_ROUTES = ['/test-stats-dinamicos', ...RUTAS_OCULTAS];

export const SCREENS = [
  // ── Productos ─────────────────────────────────────────────
  { path: '/productos', label: 'Productos', section: 'Productos', permisos: ['productos.ver'], scope: 'permiso' },
  { path: '/tienda', label: 'Tienda', section: 'Productos', permisos: ['productos.ver_tienda'], scope: 'permiso' },
  { path: '/tienda-nube/vinculaciones', label: 'Vinculaciones TN', section: 'Productos', permisos: ['tn.vinculaciones.ver'], scope: 'permiso' },
  { path: '/precios-listas', label: 'Precios por Lista', section: 'Productos', permisos: ['productos.ver'], scope: 'permiso' },
  { path: '/mla-banlist', label: 'Banlist MLAs', section: 'Productos', permisos: ['admin.gestionar_mla_banlist'], scope: 'permiso' },
  { path: '/items-sin-mla', label: 'Items sin MLA', section: 'Productos', permisos: ['admin.ver_items_sin_mla'], scope: 'permiso' },
  { path: '/prearmadas-disponibles', label: 'Prearmadas disponibles', section: 'Productos', permisos: ['produccion.ver_prearmadas_stats'], scope: 'permiso' },
  { path: '/sell-in', label: 'Sell in / Sell out', section: 'Productos', permisos: ['sell_in.ver'], scope: 'permiso' },
  { path: '/ml-publicaciones', label: 'Publicaciones ML', section: 'Productos', permisos: ['productos.ver', 'ml_ops.ver'], scope: 'permiso' },
  { path: '/abm-productos', label: 'ABM de productos', section: 'Productos', permisos: ['productos.ver'], scope: 'permiso' },
  { path: '/ml-repair-control', label: 'Control reparación', section: 'Productos', permisos: ['ml_ops.ver'], scope: 'permiso' },

  // ── Operaciones ───────────────────────────────────────────
  { path: '/pedidos-preparacion', label: 'Preparación', section: 'Operaciones', permisos: ['ordenes.ver_preparacion'], scope: 'permiso' },
  { path: '/produccion', label: 'Producción', section: 'Operaciones', permisos: ['produccion.ver_combos'], scope: 'permiso' },
  { path: '/prearmado', label: 'Prearmado', section: 'Operaciones', permisos: ['produccion.prearmar_combos'], scope: 'permiso' },
  { path: '/turbo-routing', label: 'Turbo', section: 'Operaciones', permisos: ['ordenes.gestionar_turbo_routing'], scope: 'permiso' },
  { path: '/clientes', label: 'Clientes', section: 'CRM', permisos: ['clientes.ver'], scope: 'permiso' },
  {
    path: '/ventas-fuera-pedidos',
    label: 'Venta por fuera',
    section: 'CRM',
    permisos: ['ventas_fuera.enter_orders'],
    scope: 'permiso',
    nota: 'En pruebas: factura solo en homologación de ARCA, sin validez fiscal. Facturar y hacer notas de crédito pide ventas_fuera.issue_invoices; elegir productos de prueba, ventas_fuera.use_trial_products; crear un cliente desde ahí, clientes.crear.',
  },
  { path: '/whatsapp', label: 'WhatsApp', section: 'CRM', permisos: ['whatsapp.ver'], scope: 'permiso' },
  { path: '/mail', label: 'Mail', section: 'CRM', permisos: ['mail.ver'], scope: 'permiso' },
  { path: '/crm/llamadas', label: 'Llamadas', section: 'CRM', permisos: ['clientes.ver_registro_llamadas'], scope: 'permiso' },
  { path: '/whatsapp/numeros', label: 'Números para vincular', section: 'CRM', permisos: ['whatsapp.vincular', 'whatsapp.config'], scope: 'permiso' },
  { path: '/calendario', label: 'Calendario', section: 'Organización', permisos: ['calendario.ver'], scope: 'permiso' },
  { path: '/tareas', label: 'Tareas', section: 'Organización', permisos: ['odoo.calendario_tareas'], scope: 'permiso' },
  { path: '/whatsapp/estado', label: 'Estado de WhatsApp', section: 'Gestión', permisos: ['whatsapp.config'], scope: 'permiso' },
  { path: '/crm/mi-dia', label: 'Mi día', section: 'CRM', permisos: ['crm.cargar_actividad', 'crm.ver_equipo'], scope: 'permiso' },
  { path: '/crm/equipo', label: 'Actividad del equipo', section: 'CRM', permisos: ['crm.ver_equipo'], scope: 'permiso' },
  { path: '/crm/oportunidades', label: 'Oportunidades', section: 'CRM', permisos: ['crm.oportunidades'], scope: 'permiso' },
  { path: '/crm/pipeline/metricas', label: 'Métricas del pipeline', section: 'CRM', permisos: ['crm.oportunidades'], scope: 'permiso' },
  { path: '/crm/etapas', label: 'Etapas del pipeline', section: 'CRM', permisos: ['crm.configurar_etapas'], scope: 'permiso' },
  {
    path: '/seriar-productos',
    label: 'Seriar productos',
    section: 'Operaciones',
    permisos: ['deposito.load_serials'],
    scope: 'permiso',
    nota: 'Apagado: todavía no se cargan series. Pide además el PIN del operador.',
  },
  { path: '/config-operaciones', label: 'Configuración', section: 'Operaciones', permisos: ['envios_flex.config'], scope: 'permiso' },
  { path: '/etiquetas/reescribir-lh', label: 'Reescribir ^LH', section: 'Operaciones', permisos: ['etiquetas.reescribir_lh'], scope: 'permiso' },
  { path: '/gestion-full', label: 'Gestión Full', section: 'Operaciones', permisos: ['gestion_full.ver'], scope: 'permiso' },

  // ── Consultas ─────────────────────────────────────────────
  { path: '/traza', label: 'Traza', section: 'Consultas', permisos: ['traza.ver'], scope: 'permiso' },
  { path: '/seguimiento-envios', label: 'Seguimiento Envíos', section: 'Consultas', permisos: ['seguimiento_envios.ver'], scope: 'permiso' },
  { path: '/cumpleanos', label: 'Cumpleaños', section: 'Consultas', permisos: ['cumpleanos.ver'], scope: 'permiso' },
  { path: '/inicio', label: 'Mis pendientes', section: 'Inicio', permisos: ['pendientes.ver'], scope: 'permiso' },

  // ── Soporte ───────────────────────────────────────────────
  { path: '/rma', label: 'RMA Seguimiento', section: 'Soporte', permisos: ['rma.ver'], scope: 'permiso' },
  { path: '/control-deposito', label: 'Control Depósito', section: 'Soporte', permisos: ['rma.control_deposito'], scope: 'permiso' },
  { path: '/claims', label: 'Reclamos ML', section: 'Soporte', permisos: ['rma.ver'], scope: 'permiso' },
  { path: '/ml-preguntas', label: 'Bot de Preguntas ML', section: 'Soporte', permisos: ['ml_bot.ver'], scope: 'permiso' },

  // ── Reportes ──────────────────────────────────────────────
  {
    path: '/consultas/ranking',
    label: 'Ranking productos',
    section: 'Reportes',
    permisos: ['consultas.ver_ranking', 'consultas.ver_mi_ranking'],
    scope: 'data',
    // backend/app/routers/consultas.py `_scope_user_id`: only ver_ranking (or
    // SUPERADMIN) lifts the pair filter; a full-view role does not.
    fullViewPermisos: ['consultas.ver_ranking'],
  },
  // ml_metricas router + ml_daily_metrics/board.py -> pm_scope.
  // Ventas por fuera (ODD vpf-metricas-canal-fe S5): ML metrics or the PDF sales open it; the page gates each canal.
  {
    path: '/metricas-ml',
    // One menu entry for ML and the ventas por fuera (vpf-pdf-metricas L26 A).
    label: 'Métricas',
    section: 'Reportes',
    permisos: ['ml_metricas.ver', 'ventas_ml.ver_dashboard', 'ventas_fuera.ver_metricas_pdf', 'ml_publicaciones.ver_auditoria_stock'],
    scope: 'data',
    nota: 'Con ventas_fuera.ver_metricas_pdf solo, abre fijo en Por fuera. ventas_ml.ver_dashboard abre el canal ML. Con ml_publicaciones.ver_auditoria_stock solo, lleva a Auditoría de stock.',
  },
  // The stock audit's own screen (owner 16/12), out of Métricas: same `/view/stock-audit` and permission as before.
  {
    path: '/auditoria-stock',
    label: 'Auditoría de stock',
    section: 'Reportes',
    permisos: ['ml_publicaciones.ver_auditoria_stock'],
    scope: 'data',
  },
  // The PDF sales per document with their lines and manual fixes (ODD vpf-operaciones S2/S3); fixes need subir_pdf.
  {
    path: '/ventas-fuera-listado',
    label: 'Operaciones por Fuera',
    section: 'Reportes',
    permisos: ['ventas_fuera.ver_metricas_pdf'],
    scope: 'permiso',
    nota: 'Corregir costo o producto pide ventas_fuera.subir_pdf; Total Gauss y markup, ventas_fuera.ver_ganancia.',
  },
  // The old GBP-synced dashboard, restored until the PDF operations screen is complete (ODD vpf-operaciones S4).
  {
    path: '/dashboard-ventas-fuera',
    label: 'Ventas por Fuera (anterior)',
    section: 'Reportes',
    permisos: ['ventas_fuera.ver_dashboard'],
    scope: 'permiso',
  },
  // History of the GBP PDF loads; the upload button and zone need ventas_fuera.subir_pdf.
  {
    path: '/metricas-ml/cargas',
    label: 'Cargas de PDF',
    section: 'Reportes',
    permisos: ['ventas_fuera.subir_pdf', 'ventas_fuera.ver_metricas_pdf'],
    scope: 'permiso',
    nota: 'Subir PDF pide ventas_fuera.subir_pdf.',
  },
  // dashboard_ml.py, ventas_ml.py operaciones and /rentabilidad (TabRentabilidad) -> pm_scope.
  // Now a redirect to /metricas-ml?canal=ml (vpf-pdf-metricas L26 A), out of the menu; its permission still opens it.
  {
    path: '/dashboard-metricas-ml',
    label: 'Métricas ML (anterior, abre Métricas)',
    section: OTRAS,
    permisos: ['ventas_ml.ver_dashboard'],
    scope: 'data',
  },
  // ML Ads: ml_ads router GET /ml-ads/campaigns (Aportes tab) and GET /ml-ads/display (Display tab); costs need ver_ganancia.
  // ML Ads > Cupones alone: ml_ads.ver_cupones (GET /ml-ads/cupones, /cupones/campanias, /cupones/pagados-ml; owner 21/12).
  { path: '/ml-ads-aportes', label: 'ML Ads', section: 'Reportes', permisos: ['ml_ads.ver', 'ml_ads.ver_cupones'], scope: 'permiso' },
  { path: '/ml-ventas-listado', label: 'Ventas ML', section: 'Reportes', permisos: ['ml_ops.ver'], scope: 'permiso' },
  { path: '/dashboard-tplink', label: 'Dashboard TP-Link', section: 'Reportes', permisos: ['dashboard_tplink.ver'], scope: 'permiso' },
  { path: '/dashboard-tienda-nube', label: 'Tienda Nube', section: 'Reportes', permisos: ['ventas_tn.ver_dashboard'], scope: 'permiso' },
  { path: '/mercado', label: 'Mercado', section: 'Reportes', permisos: ['nubimetrics.ver'], scope: 'permiso' },
  { path: '/calculos', label: 'Cálculos', section: 'Reportes', permisos: ['reportes.ver_calculadora'], scope: 'permiso' },
  { path: '/ultimos-cambios', label: 'Últimos Cambios', section: 'Reportes', permisos: ['productos.ver_auditoria'], scope: 'permiso' },
  { path: '/cuentas-corrientes', label: 'Cuentas Corrientes', section: 'Reportes', permisos: ['reportes.ver_cuentas_corrientes'], scope: 'permiso' },

  // ── RRHH ──────────────────────────────────────────────────
  { path: '/rrhh/empleados', label: 'Empleados', section: 'RRHH', permisos: ['rrhh.ver'], scope: 'permiso' },
  { path: '/rrhh/presentismo', label: 'Presentismo', section: 'RRHH', permisos: ['rrhh.ver'], scope: 'permiso' },
  { path: '/rrhh/sanciones', label: 'Sanciones', section: 'RRHH', permisos: ['rrhh.ver'], scope: 'permiso' },
  { path: '/rrhh/vacaciones', label: 'Vacaciones', section: 'RRHH', permisos: ['rrhh.ver'], scope: 'permiso' },
  { path: '/rrhh/cuenta-corriente', label: 'Materiales a Cargo', section: 'RRHH', permisos: ['rrhh.ver'], scope: 'permiso' },
  { path: '/rrhh/horarios', label: 'Horarios', section: 'RRHH', permisos: ['rrhh.ver'], scope: 'permiso' },
  { path: '/rrhh/horas-extras', label: 'Horas Extras', section: 'RRHH', permisos: ['rrhh.ver_horas_extras'], scope: 'permiso' },
  { path: '/rrhh/sueldos', label: 'Sueldos', section: 'RRHH', permisos: ['rrhh.ver'], scope: 'permiso' },
  { path: '/rrhh/reportes', label: 'Reportes', section: 'RRHH', permisos: ['rrhh.ver'], scope: 'permiso' },

  // ── Administración ────────────────────────────────────────
  { path: '/administracion/proveedores', label: 'Proveedores', section: 'Administración', permisos: ['administracion.ver_proveedores'], scope: 'permiso' },
  {
    path: '/administracion/compras',
    label: 'Compras',
    section: 'Administración',
    permisos: [
      'administracion.ver_ordenes_compra',
      'administracion.ver_cuentas_corrientes',
      'deposito.recibir_mercaderia',
      'tesoreria.gestionar_cheques',
      'administracion.eliminar_compras_basura',
    ],
    scope: 'permiso',
    nota: 'Cualquiera de estos permisos abre la página; cada pestaña pide el suyo.',
  },
  {
    path: '/administracion/compras-nuevas',
    label: 'Compras nuevas',
    section: 'Administración',
    permisos: ['ventas_fuera.use_trial_products'],
    scope: 'permiso',
    nota: 'En pruebas: solo productos y proveedores de prueba. Cada acción pide además el permiso de Compras que ya existe.',
  },
  { path: '/administracion/bancos', label: 'Bancos', section: 'Administración', permisos: ['administracion.ver_caja'], scope: 'permiso' },
  { path: '/administracion/impuestos', label: 'Impuestos', section: 'Administración', permisos: ['administracion.ver_proveedores'], scope: 'permiso' },
  { path: '/administracion/caja', label: 'Caja', section: 'Administración', permisos: ['administracion.ver_caja'], scope: 'permiso' },

  // ── Tickets ───────────────────────────────────────────────
  { path: '/tickets', label: 'Tickets', section: 'Tickets', permisos: ['tickets.ver'], scope: 'permiso' },
  { path: '/tickets/admin', label: 'Configuración Tickets', section: 'Tickets', permisos: ['tickets.admin'], scope: 'permiso' },
  { path: '/tickets/triage/ejemplos', label: 'Ejemplos de Corrección', section: 'Tickets', permisos: ['tickets.triage.ejemplos'], scope: 'permiso' },

  // ── Documentos ────────────────────────────────────────────
  { path: '/document-designer', label: 'Designer', section: 'Documentos', permisos: ['documentos.disenar'], scope: 'permiso' },

  // ── Gestión ───────────────────────────────────────────────
  { path: '/gestion-pm', label: 'Gestión PMs', section: 'Gestión', permisos: ['admin.gestionar_pms'], scope: 'permiso' },
  {
    path: '/mis-sub-pms',
    label: 'Mis Sub-PMs',
    section: 'Gestión',
    permisos: [],
    scope: 'public',
    nota: 'En el menú solo aparece para titulares de pares marca/categoría o con admin.gestionar_pms.',
  },
  { path: '/admin', label: 'Admin', section: 'Gestión', permisos: ['admin.ver_panel'], scope: 'permiso' },
  { path: '/api-docs', label: 'API docs', section: 'Gestión', permisos: ['admin.ver_api_docs'], scope: 'permiso' },
  { path: '/acciones-ia', label: 'Acciones IA', section: 'Gestión', permisos: ['mcp.escribir'], scope: 'permiso' },
  { path: '/gestion/alertas', label: 'Alertas', section: 'Gestión', permisos: ['alertas.gestionar'], scope: 'permiso' },
  { path: '/free-shipping-alerts', label: 'Envío Gratis', section: 'Gestión', permisos: ['alertas.ver_free_shipping'], scope: 'permiso' },

  // ── Ayuda ─────────────────────────────────────────────────
  { path: '/novedades', label: 'Novedades', section: 'Ayuda', permisos: ['novedades.ver'], scope: 'permiso' },
  { path: '/ayuda', label: 'Ayuda', section: 'Ayuda', permisos: ['ayuda.ver'], scope: 'permiso' },

  // ── Otras (routes without a sidebar entry) ────────────────
  { path: '/sell-in/tactical/nuevo', label: 'Nuevo tactical', section: OTRAS, permisos: ['sell_in.ver'], scope: 'permiso' },
  // ademas: required on top of `permisos`, all of them (App.jsx `ademas`): its calls ask notificaciones.ver.
  { path: '/notificaciones', label: 'Notificaciones', section: OTRAS, permisos: ['reportes.ver_notificaciones'], ademas: ['notificaciones.ver'], scope: 'permiso' },
  { path: '/perfiles-medidas', label: 'Perfiles de medidas', section: OTRAS, permisos: ['admin.gestionar_tn_perfiles'], scope: 'permiso' },
  {
    path: '/dashboard-ventas-fuera/vendedores-excluidos',
    label: 'Vendedores excluidos',
    section: OTRAS,
    permisos: ['ventas_fuera.ver_dashboard'],
    scope: 'permiso',
    nota: 'Además pide rol ADMIN o SUPERADMIN. Se llega desde Cargas de PDF.',
  },
].filter((screen) => !estaOculta(screen.path));

/**
 * Where each extra permission (one that does NOT decide access but acts inside
 * a screen, like `productos.editar_precios`) is listed in "Por pantalla".
 * Resolution, in order (permisosAcceso.js `pantallasDeAdicional`):
 *   1. porPantalla: a codigo listed under one or more paths goes exactly there.
 *   2. prefijos: the codigo prefix (text before the first '.') goes to these
 *      paths; [] means "no screen", so the code lands in "Otros permisos".
 *   3. Default: every screen whose access `permisos` share the prefix.
 * A code that is some screen's access permission is never an extra.
 * Each target was picked from where the frontend checks the code
 * (tienePermiso / constants in pages and components); a code nothing in the
 * frontend checks follows its prefix or, without one, ends in "Otros".
 * `screenCatalog.test.js` fails on unknown paths and on any prefix that opens
 * more than one screen without an entry in `prefijos`.
 */
export const PERMISOS_ADICIONALES = {
  prefijos: {
    // The reception's own; Seriar productos has only its access permission.
    deposito: ['/administracion/compras'],
    // Prefixes that open several screens: the screen where most of its codes act.
    productos: ['/productos'],
    admin: ['/admin'],
    administracion: ['/administracion/compras'],
    rma: ['/rma'],
    ml_ops: ['/ml-publicaciones'],
    ml_metricas: ['/metricas-ml'],
    // ver_auditoria_stock opens Auditoría de stock (and still Métricas, which sends it there); the rest (pausar,
    // vincular, editar_*, presets_compartidos) act on Publicaciones ML.
    ml_publicaciones: ['/ml-publicaciones'],
    // Opens the board (canal=ml) and the old dashboard's URL, which redirects there (vpf-pdf-metricas L26 A).
    ventas_ml: ['/metricas-ml'],
    // Opens Métricas (canal fuera), Operaciones por Fuera, Cargas de PDF and Vendedores excluidos; ver_ganancia acts on the board.
    ventas_fuera: ['/metricas-ml'],
    produccion: ['/produccion'],
    rrhh: ['/rrhh/empleados'],
    tickets: ['/tickets'],
    ordenes: ['/pedidos-preparacion'],
    alertas: ['/gestion/alertas'],
    reportes: [],
    sell_in: ['/sell-in'], // Also opens Nuevo tactical; its gestionar codes act on both, the list first.
    crm: ['/crm/mi-dia'], // Also opens Actividad del equipo, Oportunidades, Métricas and Etapas del pipeline; each screen's access code is its own.
    clientes: ['/clientes'], // Also opens Llamadas; its other codes act on the customer card.
    mail: ['/mail'], // mail.administrar opens the Admin → Mail tab; escribir acts on the inbox.
    whatsapp: ['/whatsapp'], // Also opens Números para vincular and Estado de WhatsApp; responder / ver_todas_lineas act on the inbox.
    // Prefixes no access permission uses.
    tienda: ['/tienda'],
    config: ['/admin'], // Admin tabs Comisiones / Constantes Pricing.
    gbp: ['/admin'], // gbp.ws_vendedores opens the Admin → Usuarios GBP tab.
    envios_flex: ['/pedidos-preparacion'], // TabEnviosFlex, TabCheckeoColecta.
    pedidos: ['/pedidos-preparacion'],
    promos: ['/productos', '/ml-publicaciones'], // promociones panels + PublicationPanel.
    pxq: ['/productos', '/ml-publicaciones'], // PxqPanel: Productos' promo tree, Publicaciones ML's product panel.
    sell_out: ['/sell-in'],
    equipos: ['/productos', '/ml-publicaciones'], // EquiposModal, in both screens.
    tplink: [], // Global opt-in flags (ThemeContext); tplink.solo is listed below.
  },
  porPantalla: {
    '/productos': [
      'productos.calcular_web_masivo',
      'productos.editar_precio_cuotas',
      'productos.marcar_color',
      'productos.marcar_color_lote',
    ],
    '/tienda': [
      'productos.calcular_web_masivo',
      'productos.editar_precio_cuotas',
      'productos.marcar_color',
      'productos.marcar_color_lote',
      'productos.gestionar_markups_tienda',
    ],
    // The product master's ficha (General and Specs técnicas).
    '/abm-productos': ['productos.editar_maestro', 'productos.editar_specs'],
    '/mla-banlist': ['admin.gestionar_banlist'],
    // ItemsSinMLA.jsx, including its Tienda Nube reconcile tab.
    '/items-sin-mla': [
      'admin.asignar_items_sin_mla',
      'admin.gestionar_asignaciones',
      'admin.gestionar_comparacion_banlist',
      'admin.gestionar_items_sin_mla_banlist',
      'admin.ver_anomalias_vinculadas',
      'admin.ver_comparacion_listas_ml',
      'admin.ver_tn_reconciliacion',
      'admin.gestionar_tn_publicacion',
      'admin.gestionar_tn_reconcile_banlist',
      'admin.gestionar_tn_reconcile_excepciones',
    ],
    // Vinculaciones TN: the pilot and "Empujar ahora" (tn.vinculaciones.corregir follows its prefix to this screen).
    '/tienda-nube/vinculaciones': ['admin.gestionar_tn_publicacion'],
    '/pedidos-preparacion': ['produccion.ver_preparacion', 'seguimiento_envios.flag', 'documentos.imprimir'],
    '/seguimiento-envios': ['seguimiento_envios.flag'],
    '/rma': ['rma.gestionar', 'documentos.imprimir'],
    '/claims': ['rma.gestionar'],
    '/control-deposito': ['rma.control_deposito_no_baja'],
    '/metricas-ml': ['ml_metricas.ver_ganancia', 'ventas_ml.ver_todas_marcas', 'tplink.solo', 'ventas_fuera.ver_ganancia'],
    '/dashboard-metricas-ml': ['ventas_ml.ver_todas_marcas'],
    '/ml-publicaciones': ['ml_metricas.ver_ganancia'],
    '/ml-ads-aportes': ['ml_metricas.ver_ganancia', 'ml_metricas.gestionar_aportes_ads'],
    '/notificaciones': ['reportes.recibir_notificaciones_markup', 'notificaciones.ver'],
    '/rrhh/empleados': ['rrhh.config', 'rrhh.gestionar', 'documentos.imprimir'],
    '/rrhh/presentismo': ['rrhh.gestionar', 'documentos.imprimir'],
    '/rrhh/sanciones': ['rrhh.config', 'rrhh.gestionar'],
    '/rrhh/vacaciones': ['rrhh.gestionar'],
    '/rrhh/cuenta-corriente': ['rrhh.gestionar'],
    '/rrhh/horarios': ['rrhh.config', 'rrhh.gestionar'],
    '/rrhh/horas-extras': ['rrhh.aprobar_horas_extras', 'rrhh.gestionar_horas_extras', 'rrhh.liquidar_horas_extras'],
    '/administracion/proveedores': ['administracion.consultar_afip', 'administracion.gestionar_proveedores'],
    '/administracion/impuestos': ['administracion.gestionar_proveedores'],
    '/administracion/caja': ['administracion.gestionar_caja', 'administracion.sincronizar_caja'],
    '/administracion/bancos': ['administracion.gestionar_caja'],
  },
};

/** Every permission category the backend uses (CategoriaPermiso enum + migrations). */
export const CATEGORIAS_PERMISO = {
  productos: 'Productos',
  ventas_ml: 'Ventas MercadoLibre',
  ventas_fuera: 'Ventas fuera de ML',
  ventas_tn: 'Ventas Tienda Nube',
  clientes: 'Clientes',
  crm: 'CRM',
  administracion: 'Administración del sistema',
  administracion_sector: 'Administración (sector)',
  reportes: 'Reportes',
  configuracion: 'Configuración',
  alertas: 'Alertas',
  envios_flex: 'Envíos y Flex',
  rrhh: 'RRHH',
  tickets: 'Tickets',
  documentos: 'Documentos',
  rma: 'RMA',
  ml_ops: 'Operaciones ML',
  consultas: 'Consultas',
  promos: 'Promociones ML',
  pxq: 'Precios por cantidad (PxQ)',
  deposito_sector: 'Depósito',
  tesoreria: 'Tesorería',
  etiquetas: 'Etiquetas',
  odoo: 'Odoo (calendario y tareas)',
};

/** Label for a category key, humanizing keys this file does not know yet. */
export function nombreCategoria(categoria) {
  if (!categoria) return 'Sin categoría';
  if (CATEGORIAS_PERMISO[categoria]) return CATEGORIAS_PERMISO[categoria];
  const texto = categoria.replace(/[_.-]+/g, ' ').trim();
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}
