import { useState, useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { usePermisos } from '../contexts/PermisosContext';
import { marcasPmAPI } from '../services/api';
import { useMenuPersonalStore } from '../store/menuPersonalStore';
import SidebarSection from './SidebarSection';
import MenuBuscador from './MenuBuscador';
import MENU_CLAVES from '../registry/menuClaves';
import { Package, ClipboardList, BarChart3, Settings, PanelLeftClose, PanelLeft, ChevronsDown, ChevronsUp, X, Search, Headset, Truck, Users, Ticket, FileText, Building2, Wallet, HelpCircle, Pencil, Handshake, CalendarDays, Home } from 'lucide-react';
import styles from './Sidebar.module.css';

/**
 * The path of the item to mark active; SidebarSection compares `item.path` with it. An item may carry a query
 * (e.g. `/page?tab=x`): among the items on the current pathname whose query the URL carries, the most specific wins;
 * with none, the plain pathname (the previous behavior).
 */
function rutaActiva(paths, { pathname, search }) {
  const actuales = new URLSearchParams(search);
  let mejor = pathname;
  let especificidad = -1;
  for (const path of paths) {
    const [base, query = ''] = path.split('?');
    if (base !== pathname) continue;
    const pedidos = [...new URLSearchParams(query)];
    if (!pedidos.every(([clave, valor]) => actuales.get(clave) === valor)) continue;
    if (pedidos.length > especificidad) {
      mejor = path;
      especificidad = pedidos.length;
    }
  }
  return mejor;
}

export default function Sidebar({ mobileOpen = false, onMobileClose }) {
  // Estado persistido: true = expandido fijo, false = colapsado
  const [isPinned, setIsPinned] = useState(() => {
    const saved = localStorage.getItem('sidebarPinned');
    return saved === null ? true : saved === 'true';
  });
  
  // Estado temporal para hover peek
  const [isHovering, setIsHovering] = useState(false);
  
  // Estado para expandir/colapsar todos los menús
  const [expandAll, setExpandAll] = useState(false);

  // Menu search: while there is text the results replace the sections; collapsed, the search opens as a palette.
  const [buscando, setBuscando] = useState(false);
  const [paletaAbierta, setPaletaAbierta] = useState(false);
  const cajaRef = useRef(null);
  
  const { tienePermiso, tieneAlgunPermiso } = usePermisos();
  const location = useLocation();

  // Personal menu (ODD menu-personal): entries the user hid and the chosen home page, saved in the backend. Hiding
  // only shortens the sidebar; the routes keep their permissions. `borrador` is the edit mode's working copy.
  const ocultos = useMenuPersonalStore((s) => s.ocultos);
  const inicio = useMenuPersonalStore((s) => s.inicio);
  const cargarMenu = useMenuPersonalStore((s) => s.cargar);
  const menuCargado = useMenuPersonalStore((s) => s.cargado);
  const errorCargaMenu = useMenuPersonalStore((s) => s.errorCarga);
  // Editing starts from the saved menu: before it is read, or when reading it failed, the defaults on screen are
  // not the user's menu and Guardar would erase it.
  const puedeEditar = menuCargado && !errorCargaMenu;
  const guardarMenu = useMenuPersonalStore((s) => s.guardar);
  const restablecerMenu = useMenuPersonalStore((s) => s.restablecer);
  const [borrador, setBorrador] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const [errorMenu, setErrorMenu] = useState(null);
  const editando = borrador !== null;

  useEffect(() => {
    cargarMenu();
  }, [cargarMenu]);

  const empezarEdicion = () => {
    setErrorMenu(null);
    setBorrador({ ocultos: new Set(ocultos), inicio });
  };

  const cancelarEdicion = () => {
    setErrorMenu(null);
    setBorrador(null);
  };

  const toggleOculto = (path) => {
    setBorrador((actual) => {
      const siguientes = new Set(actual.ocultos);
      if (siguientes.has(path)) siguientes.delete(path);
      else siguientes.add(path);
      return { ...actual, ocultos: siguientes };
    });
  };

  // One home page at a time; choosing the current one again clears it (back to the first permitted page).
  const elegirInicio = (path) => {
    setBorrador((actual) => ({ ...actual, inicio: actual.inicio === path ? null : path }));
  };

  const ejecutar = async (accion, mensaje) => {
    setGuardando(true);
    setErrorMenu(null);
    try {
      await accion();
      setBorrador(null);
    } catch {
      setErrorMenu(mensaje);
    } finally {
      setGuardando(false);
    }
  };

  const guardarEdicion = () =>
    ejecutar(
      () => guardarMenu({ ocultos: [...borrador.ocultos], inicio: borrador.inicio }),
      'No se pudo guardar el menú. Probá de nuevo.',
    );

  const restablecerEdicion = () =>
    ejecutar(() => restablecerMenu(), 'No se pudo restablecer el menú. Probá de nuevo.');

  // Sub-PM delegation (sub-pm-scope-marcas): "Mis Sub-PMs" is data-scoped for
  // regular users — only shown to titulares of ≥1 (marca, categoria) pair,
  // discovered via GET /marcas-pm/mis-titularidades. Admins (admin.gestionar_pms)
  // always see it: they manage every pair, even with zero titularidades.
  const [tieneTitularidades, setTieneTitularidades] = useState(false);
  useEffect(() => {
    let cancelado = false;
    marcasPmAPI.misTitularidades()
      .then(({ data }) => {
        if (!cancelado) setTieneTitularidades((data?.total || 0) > 0);
      })
      .catch(() => {
        if (!cancelado) setTieneTitularidades(false);
      });
    return () => { cancelado = true; };
  }, []);

  // Persiste el estado de pin
  useEffect(() => {
    const value = isPinned.toString();
    localStorage.setItem('sidebarPinned', value);
    
    // Disparar custom event para sincronizar AppLayout en la misma tab
    window.dispatchEvent(new CustomEvent('sidebarChange', {
      detail: { key: 'sidebarPinned', value }
    }));
  }, [isPinned]);

  const togglePin = () => {
    setIsPinned(!isPinned);
    setIsHovering(false); // Reset hover state al cambiar pin
  };

  const handleMouseEnter = () => {
    if (!isPinned) {
      setIsHovering(true);
    }
  };

  const handleMouseLeave = () => {
    if (!isPinned) {
      setIsHovering(false);
    }
  };

  // Determina si el sidebar está efectivamente expandido
  // En mobile, siempre expandido cuando está abierto (no hay hover)
  // While editing the menu it stays expanded, so the choices never vanish on mouse leave.
  const isExpanded = isPinned || isHovering || mobileOpen || editando;

  // Menú de navegación estructurado
  const menuSections = [
    {
      // Owner: a first section for the start of the day, open to everyone.
      id: 'inicio',
      title: 'Inicio',
      icon: Home,
      defaultOpen: false,
      items: [
        { label: 'Mis pendientes', path: '/inicio', permiso: 'pendientes.ver', badge: 'Nuevo' },
      ],
    },
    {
      id: 'productos',
      title: 'Productos',
      icon: Package,
      defaultOpen: true,
      items: [
        { label: 'Publicaciones ML', path: '/ml-publicaciones', permiso: 'productos.ver,ml_ops.ver', multiple: true, badge: 'Nuevo' },
        { label: 'ABM de productos', path: '/abm-productos', permiso: 'productos.ver', badge: 'Nuevo' },
        { label: 'Tienda', path: '/tienda', permiso: 'productos.ver_tienda' },
        { label: 'Vinculaciones TN', path: '/tienda-nube/vinculaciones', permiso: 'tn.vinculaciones.ver', badge: 'Nuevo' },
        { label: 'Precios por Lista', path: '/precios-listas', permiso: 'productos.ver' },
        { label: 'Banlist MLAs', path: '/mla-banlist', permiso: 'admin.gestionar_mla_banlist' },
        { label: 'Items sin MLA', path: '/items-sin-mla', permiso: 'admin.ver_items_sin_mla' },
        { label: 'Prearmadas disponibles', path: '/prearmadas-disponibles', permiso: 'produccion.ver_prearmadas_stats' },
        { label: 'Sell in / Sell out', path: '/sell-in', permiso: 'sell_in.ver' },
        { label: 'Control reparación', path: '/ml-repair-control', permiso: 'ml_ops.ver', badge: 'Nuevo' },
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
        { label: 'Turbo', path: '/turbo-routing', permiso: 'ordenes.gestionar_turbo_routing' },
        { label: 'Configuración', path: '/config-operaciones', permiso: 'envios_flex.config' },
        { label: 'Reescribir ^LH', path: '/etiquetas/reescribir-lh', permiso: 'etiquetas.reescribir_lh' },
        { label: 'Gestión Full', path: '/gestion-full', permiso: 'gestion_full.ver', badge: 'Nuevo' },
      ],
    },
    {
      // Sales and customers (owner: "no existe el menú CRM, lo metiste todo dentro de operaciones").
      id: 'crm',
      title: 'CRM',
      icon: Handshake,
      defaultOpen: false,
      items: [
        { label: 'Mi día', path: '/crm/mi-dia', permiso: 'crm.cargar_actividad,crm.ver_equipo', multiple: true, badge: 'Nuevo' },
        { label: 'Clientes', path: '/clientes', permiso: 'clientes.ver' },
        { label: 'WhatsApp', path: '/whatsapp', permiso: 'whatsapp.ver', badge: 'Nuevo' },
        { label: 'Mail', path: '/mail', permiso: 'mail.ver', badge: 'Nuevo' },
        { label: 'Actividad del equipo', path: '/crm/equipo', permiso: 'crm.ver_equipo', badge: 'Nuevo' },
        { label: 'Oportunidades', path: '/crm/oportunidades', permiso: 'crm.oportunidades', badge: 'Nuevo' },
        { label: 'Métricas del pipeline', path: '/crm/pipeline/metricas', permiso: 'crm.oportunidades', badge: 'Nuevo' },
        { label: 'Etapas del pipeline', path: '/crm/etapas', permiso: 'crm.configurar_etapas', badge: 'Nuevo' },
        { label: 'Números para vincular', path: '/whatsapp/numeros', permiso: 'whatsapp.vincular,whatsapp.config', multiple: true, badge: 'Nuevo' },
      ],
    },
    {
      // Agenda for everyone: the calendar (and the Odoo tasks when they land).
      id: 'organizacion',
      title: 'Organización',
      icon: CalendarDays,
      defaultOpen: false,
      items: [
        { label: 'Calendario', path: '/calendario', permiso: 'calendario.ver', badge: 'Nuevo' },
        { label: 'Tareas', path: '/tareas', permiso: 'odoo.calendario_tareas', badge: 'Nuevo' },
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
        { label: 'Cumpleaños', path: '/cumpleanos', permiso: 'cumpleanos.ver' },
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
        // The route opens with ml_metricas.ver (screen catalog), but the menu lists it only for ver_ganancia: without it
        // the page shows nothing but a notice.
        // Own permission (owner 21/12); the figures still need ml_metricas.ver_ganancia, so the entry asks for both.
        { label: 'ML Ads', path: '/ml-ads-aportes', permiso: 'ml_ads.ver', visibleIf: () => tienePermiso('ml_ads.ver') && tienePermiso('ml_metricas.ver_ganancia'), badge: 'Nuevo' },
        { label: 'Ventas ML', path: '/ml-ventas-listado', permiso: 'ml_ops.ver' },
        { label: 'Dashboard TP-Link', path: '/dashboard-tplink', permiso: 'dashboard_tplink.ver' },
        { label: 'Operaciones por Fuera', path: '/ventas-fuera-listado', permiso: 'ventas_fuera.ver_metricas_pdf' },
        { label: 'Ventas por Fuera (anterior)', path: '/dashboard-ventas-fuera', permiso: 'ventas_fuera.ver_dashboard' },
        { label: 'Cargas de PDF', path: '/metricas-ml/cargas', permiso: 'ventas_fuera.subir_pdf,ventas_fuera.ver_metricas_pdf', multiple: true },
        { label: 'Tienda Nube', path: '/dashboard-tienda-nube', permiso: 'ventas_tn.ver_dashboard' },
        { label: 'Mercado', path: '/mercado', permiso: 'nubimetrics.ver', badge: 'Nuevo' },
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
        { label: 'Estado de WhatsApp', path: '/whatsapp/estado', permiso: 'whatsapp.config', badge: 'Nuevo' },
      ],
    },
    {
      id: 'ayuda',
      title: 'Ayuda',
      icon: HelpCircle,
      defaultOpen: false,
      items: [
        // Feature announcements and the end-user help manual: each has its own permission (owner 21/12).
        { label: 'Novedades', path: '/novedades', permiso: 'novedades.ver' },
        { label: 'Ayuda', path: '/ayuda', permiso: 'ayuda.ver' },
      ],
    },
  ];

  const esVisible = (item) => {
    // Ítem con visibilidad data-scoped (no permiso admin) — ej. "Mis Sub-PMs"
    if (item.visibleIf) return item.visibleIf();
    // Sin permiso definido → visible para todos
    if (!item.permiso) return true;
    if (item.multiple) {
      // Si tiene múltiples permisos separados por coma
      const permisos = item.permiso.split(',');
      return tieneAlgunPermiso(permisos);
    }
    return tienePermiso(item.permiso);
  };

  // Outside the edit mode, the entries the user hid are left out of the sidebar (they stay reachable by URL).
  const ocultosSet = new Set(ocultos);
  const enMenu = (item) => esVisible(item) && (editando || !ocultosSet.has(item.path));

  // What the search may find: every entry the user has permission for, including the ones hidden in the personal
  // menu (owner: hiding in the sidebar must not lose a screen); those are tagged `oculto` in the results.
  const seccionesBuscables = menuSections
    .map((section) => ({
      ...section,
      items: section.items.filter(esVisible).map((item) => (ocultosSet.has(item.path) ? { ...item, oculto: true } : item)),
    }))
    .filter((section) => section.items.length > 0);
  const cerrarPaleta = () => setPaletaAbierta(false);

  // Shortcut: the key left of 1 ("º" on the Spanish layout, Backquote anywhere), outside a text field; no screen
  // uses it. With the box on screen it focuses it, otherwise it opens the palette.
  // On a phone the sidebar is off screen unless the mobile menu is open: the box is not reachable there.
  const fueraDePantalla = !mobileOpen && Boolean(window.matchMedia?.('(max-width: 768px)')?.matches);
  const buscadorVisible = isExpanded && !editando && !fueraDePantalla;
  useEffect(() => {
    const enCampo = (el) => el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName));
    const atajo = (e) => {
      if ((e.key !== 'º' && e.code !== 'Backquote') || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented || enCampo(e.target)) return;
      // While editing the menu there is no search: it would also find the entries being hidden.
      if (editando) return;
      e.preventDefault();
      if (buscadorVisible && cajaRef.current) cajaRef.current.focus();
      else setPaletaAbierta(true);
    };
    window.addEventListener('keydown', atajo);
    return () => window.removeEventListener('keydown', atajo);
  }, [buscadorVisible, editando]);

  const currentPath = rutaActiva(
    menuSections.flatMap((section) => section.items.filter(enMenu).map((item) => item.path)),
    location,
  );

  return (
    <>
      {/* Overlay para cerrar sidebar en mobile */}
      {mobileOpen && (
        <div 
          className={styles.overlay} 
          onClick={onMobileClose}
          aria-hidden="true"
        />
      )}
      
      <aside
        className={styles.sidebar}
        data-pinned={isPinned}
        data-expanded={isExpanded}
        data-mobile-open={mobileOpen}
        onMouseEnter={handleMouseEnter}
        onMouseLeave={handleMouseLeave}
      >
      {/* Close button - Solo mobile */}
      <button
        onClick={onMobileClose}
        className={styles.mobileCloseBtn}
        aria-label="Cerrar menú"
      >
        <X size={20} />
      </button>

      {/* Expand/Collapse All - Arriba */}
      {isExpanded && (
        <button
          onClick={() => setExpandAll(!expandAll)}
          className={styles.expandAllBtn}
          aria-label={expandAll ? 'Colapsar todos' : 'Expandir todos'}
          title={expandAll ? 'Colapsar todos' : 'Expandir todos'}
        >
          {expandAll ? <ChevronsUp size={16} /> : <ChevronsDown size={16} />}
        </button>
      )}

      {/* Menu search: a box when the sidebar is open, a button that opens the palette when it is collapsed */}
      {!editando && (isExpanded ? (
        <div className={styles.buscador}>
          <MenuBuscador
            secciones={seccionesBuscables}
            claves={MENU_CLAVES}
            onBuscando={setBuscando}
            onIr={onMobileClose}
            inputRef={cajaRef}
          />
        </div>
      ) : (
        <button
          type="button"
          className={styles.buscarBtn}
          onClick={() => setPaletaAbierta(true)}
          aria-label="Buscar en el menú"
          title="Buscar en el menú"
        >
          <Search size={18} aria-hidden="true" />
        </button>
      ))}

      {/* Navigation */}
      <nav className={styles.nav} hidden={buscando && isExpanded && !editando}>
        {menuSections.map((section) => {
          // Filtrar ítems con permisos
          const visibleItems = section.items.filter(enMenu);

          // Solo mostrar sección si tiene ítems visibles
          if (visibleItems.length === 0) return null;

          return (
            <SidebarSection
              key={section.id}
              title={section.title}
              icon={section.icon}
              items={visibleItems}
              defaultOpen={section.defaultOpen}
              isExpanded={isExpanded}
              currentPath={currentPath}
              forceOpen={expandAll}
              onItemClick={onMobileClose}
              inicio={editando ? borrador.inicio : inicio}
              editando={editando}
              ocultos={editando ? borrador.ocultos : ocultosSet}
              onToggleOculto={toggleOculto}
              onElegirInicio={elegirInicio}
            />
          );
        })}
      </nav>

      {/* Personal menu: edit button, or the edit mode's actions */}
      {editando ? (
        <div className={styles.editPanel}>
          <p className={styles.editHint}>
            Tildá lo que querés ver y tocá la casita para elegir tu página de inicio.
          </p>
          {errorMenu && (
            <p className={styles.editError} role="alert">
              {errorMenu}
            </p>
          )}
          <div className={styles.editActions}>
            <button type="button" className={styles.btnRestablecer} onClick={restablecerEdicion} disabled={guardando}>
              Restablecer
            </button>
            <button type="button" className={styles.btnCancelar} onClick={cancelarEdicion} disabled={guardando}>
              Cancelar
            </button>
            <button type="button" className={styles.btnGuardar} onClick={guardarEdicion} disabled={guardando}>
              {guardando ? 'Guardando…' : 'Guardar'}
            </button>
          </div>
        </div>
      ) : (
        <button
          type="button"
          onClick={empezarEdicion}
          className={styles.editBtn}
          disabled={!puedeEditar}
          aria-label="Editar menú"
          title={
            errorCargaMenu
              ? 'No se pudo leer tu menú guardado. Recargá la página para editarlo.'
              : 'Editar menú: ocultar entradas y elegir la página de inicio'
          }
        >
          <Pencil size={16} aria-hidden="true" />
          {isExpanded && <span className={styles.editBtnLabel}>Editar menú</span>}
        </button>
      )}

      {/* Toggle Sidebar - Abajo */}
      <button
        onClick={togglePin}
        className={styles.toggleBtn}
        aria-label={isPinned ? 'Colapsar sidebar' : 'Expandir sidebar'}
        title={isPinned ? 'Colapsar sidebar' : 'Expandir sidebar'}
        data-flipped={!isPinned}
      >
        <PanelLeftClose size={20} />
      </button>
    </aside>

      {paletaAbierta && (
        <div className={styles.paletaFondo} onMouseDown={cerrarPaleta}>
          <div
            className={styles.paleta}
            role="dialog"
            aria-modal="true"
            aria-label="Buscar en el menú"
            onMouseDown={(e) => e.stopPropagation()}
          >
            <MenuBuscador
              secciones={seccionesBuscables}
              claves={MENU_CLAVES}
              onIr={cerrarPaleta}
              onCerrar={cerrarPaleta}
              autoFocus
            />
          </div>
        </div>
      )}
    </>
  );
}
