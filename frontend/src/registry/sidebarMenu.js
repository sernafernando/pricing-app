import { Package, ClipboardList, BarChart3, Settings, Search, Headset, Users, Ticket, FileText, Building2, HelpCircle, Handshake, CalendarDays, Home } from 'lucide-react';
import { estaOculta } from './pantallasOcultas';

/**
 * The sidebar's menu (Sidebar.jsx renders it) and, from the same entries, the page a user lands on after login
 * (SmartRedirect). Each item: { label, path, permiso?, multiple?, visibleIf?, newSince?, landing? }.
 *   - permiso: the code that shows it; with `multiple`, several codes separated by commas, any of them.
 *   - visibleIf: data-scoped visibility (e.g. "Mis Sub-PMs"), instead of `permiso`.
 *   - newSince: page release date (YYYY-MM-DD, Argentina); Nuevo lasts 14 calendar days.
 *   - landing: false for the pages almost every user has (the day's start, calendar, birthdays, news, help, each
 *     with its own permission since owner 21/12), so they never replace a user's work page as the landing.
 *
 * The screens switched off for everyone (pantallasOcultas.js) are left out.
 *
 * `tieneTitularidades`: whether the user owns brand pairs (Sidebar asks the API); SmartRedirect passes false.
 */
export function buildMenuSections({ tienePermiso, tieneTitularidades = false }) {
  return [
  {
    // Owner: a first section for the start of the day (Mis pendientes needs pendientes.ver).
    id: 'inicio',
    title: 'Inicio',
    icon: Home,
    defaultOpen: false,
    items: [
      { label: 'Mis pendientes', path: '/inicio', permiso: 'pendientes.ver', newSince: '2026-12-10', landing: false },
    ],
  },
  {
    id: 'productos',
    title: 'Productos',
    icon: Package,
    defaultOpen: true,
    items: [
      { label: 'Publicaciones ML', path: '/ml-publicaciones', permiso: 'productos.ver,ml_ops.ver', multiple: true, newSince: '2026-10-09' },
      { label: 'ABM de productos', path: '/abm-productos', permiso: 'productos.ver', newSince: '2026-11-16' },
      { label: 'Tienda', path: '/tienda', permiso: 'productos.ver_tienda' },
      { label: 'Vinculaciones TN', path: '/tienda-nube/vinculaciones', permiso: 'tn.vinculaciones.ver', newSince: '2026-12-16' },
      { label: 'Precios por Lista', path: '/precios-listas', permiso: 'productos.ver' },
      { label: 'Banlist MLAs', path: '/mla-banlist', permiso: 'admin.gestionar_mla_banlist' },
      { label: 'Items sin MLA', path: '/items-sin-mla', permiso: 'admin.ver_items_sin_mla' },
      { label: 'Prearmadas disponibles', path: '/prearmadas-disponibles', permiso: 'produccion.ver_prearmadas_stats' },
      { label: 'Sell in / Sell out', path: '/sell-in', permiso: 'sell_in.ver' },
      { label: 'Control reparación', path: '/ml-repair-control', permiso: 'ml_ops.ver', newSince: '2026-11-04' },
    ],
  },
  {
    id: 'operaciones',
    title: 'Operaciones',
    icon: ClipboardList,
    defaultOpen: false,
    items: [
      { label: 'Preparación', path: '/pedidos-preparacion', permiso: 'ordenes.ver_preparacion' },
      { label: 'Producción', path: '/produccion', permiso: 'produccion.ver_combos' },
      { label: 'Prearmado', path: '/prearmado', permiso: 'produccion.prearmar_combos' },
      { label: 'Seriar productos', path: '/seriar-productos', permiso: 'deposito.load_serials', newSince: '2026-12-29' },
      { label: 'Turbo', path: '/turbo-routing', permiso: 'ordenes.gestionar_turbo_routing' },
      { label: 'Configuración', path: '/config-operaciones', permiso: 'envios_flex.config' },
      { label: 'Reescribir ^LH', path: '/etiquetas/reescribir-lh', permiso: 'etiquetas.reescribir_lh' },
      { label: 'Gestión Full', path: '/gestion-full', permiso: 'gestion_full.ver', newSince: '2026-10-30' },
    ],
  },
  {
    // Sales and customers (owner: "no existe el menú CRM, lo metiste todo dentro de operaciones").
    id: 'crm',
    title: 'CRM',
    icon: Handshake,
    defaultOpen: false,
    items: [
      { label: 'Mi día', path: '/crm/mi-dia', permiso: 'crm.cargar_actividad,crm.ver_equipo', multiple: true, newSince: '2026-12-11' },
      { label: 'Clientes', path: '/clientes', permiso: 'clientes.ver' },
      { label: 'Venta por fuera', path: '/ventas-fuera-pedidos', permiso: 'ventas_fuera.enter_orders', newSince: '2026-12-23' },
      { label: 'WhatsApp', path: '/whatsapp', permiso: 'whatsapp.ver', newSince: '2026-12-04' },
      { label: 'Mail', path: '/mail', permiso: 'mail.ver', newSince: '2026-12-14' },
      { label: 'Llamadas', path: '/crm/llamadas', permiso: 'clientes.ver_registro_llamadas', newSince: '2026-12-23' },
      { label: 'Actividad del equipo', path: '/crm/equipo', permiso: 'crm.ver_equipo', newSince: '2026-12-11' },
      { label: 'Oportunidades', path: '/crm/oportunidades', permiso: 'crm.oportunidades', newSince: '2026-12-10' },
      { label: 'Métricas del pipeline', path: '/crm/pipeline/metricas', permiso: 'crm.oportunidades', newSince: '2026-12-11' },
      { label: 'Etapas del pipeline', path: '/crm/etapas', permiso: 'crm.configurar_etapas', newSince: '2026-12-10' },
      { label: 'Números para vincular', path: '/whatsapp/numeros', permiso: 'whatsapp.vincular,whatsapp.config', multiple: true, newSince: '2026-12-03' },
    ],
  },
  {
    // Agenda: the calendar (calendario.ver) and the Odoo tasks.
    id: 'organizacion',
    title: 'Organización',
    icon: CalendarDays,
    defaultOpen: false,
    items: [
      { label: 'Calendario', path: '/calendario', permiso: 'calendario.ver', newSince: '2026-12-10', landing: false },
      { label: 'Tareas', path: '/tareas', permiso: 'odoo.calendario_tareas', newSince: '2026-12-10' },
    ],
  },
  {
    id: 'consultas',
    title: 'Consultas',
    icon: Search,
    defaultOpen: false,
    items: [
      { label: 'Traza', path: '/traza', permiso: 'traza.ver' },
      { label: 'Seguimiento Envíos', path: '/seguimiento-envios', permiso: 'seguimiento_envios.ver' },
      { label: 'Cumpleaños', path: '/cumpleanos', permiso: 'cumpleanos.ver', landing: false },
    ],
  },
  {
    id: 'soporte',
    title: 'Soporte',
    icon: Headset,
    defaultOpen: false,
    items: [
      { label: 'RMA Seguimiento', path: '/rma', permiso: 'rma.ver' },
      { label: 'Control Depósito', path: '/control-deposito', permiso: 'rma.control_deposito' },
      { label: 'Reclamos ML', path: '/claims', permiso: 'rma.ver' },
      { label: 'Bot de Preguntas ML', path: '/ml-preguntas', permiso: 'ml_bot.ver' },
    ],
  },
  {
    id: 'reportes',
    title: 'Reportes',
    icon: BarChart3,
    defaultOpen: false,
    items: [
      { label: 'Ranking productos', path: '/consultas/ranking', permiso: 'consultas.ver_ranking,consultas.ver_mi_ranking', multiple: true },
      // ODD vpf-pdf-metricas L26 (A): ML and the ventas por fuera are views of ONE board, so one entry; the page
      // offers the channels each viewer may use (a PDF-only one gets Por fuera). /dashboard-metricas-ml redirects here.
      { label: 'Métricas', path: '/metricas-ml', permiso: 'ml_metricas.ver,ventas_ml.ver_dashboard,ventas_fuera.ver_metricas_pdf', multiple: true },
      // Its own entry, out of Métricas (owner 16/12); an old /metricas-ml link to the audit lands here.
      { label: 'Auditoría de stock', path: '/auditoria-stock', permiso: 'ml_publicaciones.ver_auditoria_stock' },
      // Own permission (owner 21/12); the figures still need ml_metricas.ver_ganancia, so the entry asks for both.
      // Aportes/Display need ML Ads with the profit view; Cupones alone its own permission (owner 21/12).
      { label: 'ML Ads', path: '/ml-ads-aportes', permiso: 'ml_ads.ver,ml_ads.ver_cupones', multiple: true, visibleIf: () => (tienePermiso('ml_ads.ver') && tienePermiso('ml_metricas.ver_ganancia')) || tienePermiso('ml_ads.ver_cupones'), newSince: '2026-10-23' },
      { label: 'Ventas ML', path: '/ml-ventas-listado', permiso: 'ml_ops.ver' },
      { label: 'Dashboard TP-Link', path: '/dashboard-tplink', permiso: 'dashboard_tplink.ver' },
      { label: 'Operaciones por Fuera', path: '/ventas-fuera-listado', permiso: 'ventas_fuera.ver_metricas_pdf' },
      { label: 'Ventas por Fuera (anterior)', path: '/dashboard-ventas-fuera', permiso: 'ventas_fuera.ver_dashboard' },
      { label: 'Cargas de PDF', path: '/metricas-ml/cargas', permiso: 'ventas_fuera.subir_pdf,ventas_fuera.ver_metricas_pdf', multiple: true },
      { label: 'Tienda Nube', path: '/dashboard-tienda-nube', permiso: 'ventas_tn.ver_dashboard' },
      { label: 'Mercado', path: '/mercado', permiso: 'nubimetrics.ver', newSince: '2026-12-10' },
      { label: 'Cálculos', path: '/calculos', permiso: 'reportes.ver_calculadora' },
      { label: 'Últimos Cambios', path: '/ultimos-cambios', permiso: 'productos.ver_auditoria' },
      { label: 'Cuentas Corrientes', path: '/cuentas-corrientes', permiso: 'reportes.ver_cuentas_corrientes' },
    ],
  },
  {
    id: 'rrhh',
    title: 'RRHH',
    icon: Users,
    defaultOpen: false,
    items: [
      { label: 'Empleados', path: '/rrhh/empleados', permiso: 'rrhh.ver' },
      { label: 'Presentismo', path: '/rrhh/presentismo', permiso: 'rrhh.ver' },
      { label: 'Sanciones', path: '/rrhh/sanciones', permiso: 'rrhh.ver' },
      { label: 'Vacaciones', path: '/rrhh/vacaciones', permiso: 'rrhh.ver' },
      { label: 'Materiales a Cargo', path: '/rrhh/cuenta-corriente', permiso: 'rrhh.ver' },
      { label: 'Horarios', path: '/rrhh/horarios', permiso: 'rrhh.ver' },
      { label: 'Horas Extras', path: '/rrhh/horas-extras', permiso: 'rrhh.ver_horas_extras' },
      { label: 'Sueldos', path: '/rrhh/sueldos', permiso: 'rrhh.ver' },
      { label: 'Reportes', path: '/rrhh/reportes', permiso: 'rrhh.ver' },
    ],
  },
  {
    id: 'administracion',
    title: 'Administración',
    icon: Building2,
    defaultOpen: false,
    items: [
      { label: 'Proveedores', path: '/administracion/proveedores', permiso: 'administracion.ver_proveedores' },
      {
        label: 'Compras',
        path: '/administracion/compras',
        multiple: true,
        permiso:
          'administracion.ver_ordenes_compra,administracion.ver_cuentas_corrientes,deposito.recibir_mercaderia,tesoreria.gestionar_cheques,administracion.eliminar_compras_basura',
      },
      { label: 'Compras nuevas', path: '/administracion/compras-nuevas', permiso: 'ventas_fuera.use_trial_products', newSince: '2026-12-29' },
      { label: 'Bancos', path: '/administracion/bancos', permiso: 'administracion.ver_caja' },
      { label: 'Impuestos', path: '/administracion/impuestos', permiso: 'administracion.ver_proveedores' },
      { label: 'Caja', path: '/administracion/caja', permiso: 'administracion.ver_caja' },
    ],
  },
  {
    id: 'tickets',
    title: 'Tickets',
    icon: Ticket,
    defaultOpen: false,
    items: [
      { label: 'Tickets', path: '/tickets', permiso: 'tickets.ver' },
      { label: 'Configuración Tickets', path: '/tickets/admin', permiso: 'tickets.admin' },
      { label: 'Ejemplos de Corrección', path: '/tickets/triage/ejemplos', permiso: 'tickets.triage.ejemplos' },
    ],
  },
  {
    id: 'documentos',
    title: 'Documentos',
    icon: FileText,
    defaultOpen: false,
    items: [
      { label: 'Designer', path: '/document-designer', permiso: 'documentos.disenar' },
    ],
  },
  {
    id: 'gestion',
    title: 'Gestión',
    icon: Settings,
    defaultOpen: false,
    items: [
      { label: 'Gestión PMs', path: '/gestion-pm', permiso: 'admin.gestionar_pms' },
      { label: 'Mis Sub-PMs', path: '/mis-sub-pms', visibleIf: () => tieneTitularidades || tienePermiso('admin.gestionar_pms') },
      { label: 'Admin', path: '/admin', permiso: 'admin.ver_panel' },
      { label: 'API docs', path: '/api-docs', permiso: 'admin.ver_api_docs' },
      { label: 'Acciones IA', path: '/acciones-ia', permiso: 'mcp.escribir' },
      { label: 'Alertas', path: '/gestion/alertas', permiso: 'alertas.gestionar' },
      { label: 'Envío Gratis', path: '/free-shipping-alerts', permiso: 'alertas.ver_free_shipping' },
      { label: 'Estado de WhatsApp', path: '/whatsapp/estado', permiso: 'whatsapp.config', newSince: '2026-12-10' },
    ],
  },
  {
    id: 'ayuda',
    title: 'Ayuda',
    icon: HelpCircle,
    defaultOpen: false,
    items: [
      // Feature announcements and the end-user help manual: each has its own permission (owner 21/12).
      { label: 'Novedades', path: '/novedades', permiso: 'novedades.ver', landing: false },
      { label: 'Ayuda', path: '/ayuda', permiso: 'ayuda.ver', landing: false },
    ],
  },
  ].map((section) => ({ ...section, items: section.items.filter((item) => !estaOculta(item.path)) }));
}

/** Whether the user sees a menu item: `visibleIf`, else its permission (any of them with `multiple`), else open. */
export function itemVisible(item, { tienePermiso, tieneAlgunPermiso }) {
  if (item.visibleIf) return item.visibleIf();
  if (!item.permiso) return true;
  if (item.multiple) return tieneAlgunPermiso(item.permiso.split(','));
  return tienePermiso(item.permiso);
}

/**
 * Owner 21/12 ("si pusimos el sistema de home con un botón, debería caer por default en alguna de las ventanas que
 * tiene"): the first entry of the user's own menu, in menu order, that needs a permission the user has. Entries the
 * user hid in the personal menu are skipped (unless they hid them all), and so are the pages everyone has
 * (`landing: false`, or no permission). Null when there is none (the caller sends the user to /fichaje).
 */
export function primeraPaginaDelMenu({ tienePermiso, tieneAlgunPermiso, ocultos = [] }) {
  const candidatas = buildMenuSections({ tienePermiso })
    .flatMap((section) => section.items)
    .filter((item) => item.permiso && item.landing !== false && itemVisible(item, { tienePermiso, tieneAlgunPermiso }))
    .map((item) => item.path);
  // A user who hid every page they have still lands on one of them, never on /fichaje.
  const ocultosSet = new Set(ocultos);
  return candidatas.find((path) => !ocultosSet.has(path)) ?? candidatas[0] ?? null;
}
