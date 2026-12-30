import { useState, useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { usePermisos } from '../contexts/PermisosContext';
import { marcasPmAPI } from '../services/api';
import { useMenuPersonalStore } from '../store/menuPersonalStore';
import { useAuthStore } from '../store/authStore';
import { useSidebarNewBadges } from '../hooks/useSidebarNewBadges';
import SidebarSection from './SidebarSection';
import MenuBuscador from './MenuBuscador';
import MENU_CLAVES from '../registry/menuClaves';
import { buildMenuSections, itemVisible } from '../registry/sidebarMenu';
import { PanelLeftClose, ChevronsDown, ChevronsUp, X, Search, Pencil } from 'lucide-react';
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
  const userId = useAuthStore((state) => state.user?.id);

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

  const menuSections = buildMenuSections({ tienePermiso, tieneTitularidades });

  const esVisible = (item) => itemVisible(item, { tienePermiso, tieneAlgunPermiso });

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

  const permittedItems = seccionesBuscables.flatMap((section) => section.items);
  const openedPath = rutaActiva(permittedItems.map((item) => item.path), location);
  const newBadgeState = useSidebarNewBadges(userId, permittedItems.find((item) => item.path === openedPath));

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
              newBadgeState={newBadgeState}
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
