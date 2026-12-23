import { useEffect } from 'react';
import { Navigate } from 'react-router-dom';
import { usePermisos } from '../contexts/PermisosContext';
import { useMenuPersonalStore } from '../store/menuPersonalStore';
import { SCREENS, OTRAS } from '../registry/screenCatalog';
import { primeraPaginaDelMenu } from '../registry/sidebarMenu';
import FullScreenLoader from './FullScreenLoader';

/**
 * Whether the user may still open the home page they chose (ODD menu-personal S3): it must be a screen of the app
 * (query aside, e.g. `/metricas-ml?canal=fuera`) whose route permissions, any-of like App.jsx, the user holds; a
 * screen without permissions is open to any logged-in user.
 */
function inicioPermitido(inicio, tienePermiso) {
  if (!inicio) return false;
  const screen = SCREENS.find((s) => s.path === inicio.split('?')[0]);
  if (!screen) return false;
  // `ademas`: required on top of `permisos`, all of them (App.jsx `ademas`, e.g. Notificaciones needs notificaciones.ver).
  const ademas = (screen.ademas || []).every((codigo) => tienePermiso(codigo));
  return ademas && (screen.permisos.length === 0 || screen.permisos.some((codigo) => tienePermiso(codigo)));
}

/**
 * The landing after login: (1) the home page the user chose with the sidebar's home button, while still permitted;
 * (2) else the first page of the user's own menu they may open (`primeraPaginaDelMenu`, same entries as the
 * sidebar, never a hand-kept list), or else a screen outside the menu they may open; (3) else /fichaje (a user with no work page, e.g. the FICHAJE role).
 *
 * Nota: la resiliencia ante fallos de carga de permisos (retry + estado de
 * error) vive en PermisosContext/ProtectedRoute. Acá un set de permisos vacío
 * ya es un estado VÁLIDO (rol FICHAJE) y se redirige a /fichaje.
 */
export default function SmartRedirect() {
  const { tienePermiso, tieneAlgunPermiso, loading, initialized } = usePermisos();
  const inicio = useMenuPersonalStore((s) => s.inicio);
  const ocultos = useMenuPersonalStore((s) => s.ocultos);
  const menuCargado = useMenuPersonalStore((s) => s.cargado);
  const cargarMenu = useMenuPersonalStore((s) => s.cargar);

  useEffect(() => {
    if (!menuCargado) cargarMenu();
  }, [menuCargado, cargarMenu]);

  // Esperar hasta que los permisos y el menú personal estén cargados
  if (loading || !initialized || !menuCargado) {
    return <FullScreenLoader />;
  }

  // The home page the user chose in the sidebar, while they may still open it; otherwise the first permitted one.
  if (inicioPermitido(inicio, tienePermiso)) {
    return <Navigate to={inicio} replace />;
  }

  // Otherwise the first page of the user's own menu they may open (owner 21/12), derived from the sidebar's entries.
  // With no menu page, a screen outside the menu the user may open (e.g. /notificaciones) beats /fichaje.
  const primera = primeraPaginaDelMenu({ tienePermiso, tieneAlgunPermiso, ocultos })
    ?? SCREENS.find((s) => s.section === OTRAS && s.permisos.length > 0 && inicioPermitido(s.path, tienePermiso))?.path;
  if (primera) {
    return <Navigate to={primera} replace />;
  }

  // User has zero permissions but is authenticated → likely FICHAJE role → redirect to /fichaje
  const token = localStorage.getItem('token');
  if (token) {
    return <Navigate to="/fichaje" replace state={{ desdePricing: true }} />;
  }

  // Not authenticated at all
  return <Navigate to="/login" replace />;
}
