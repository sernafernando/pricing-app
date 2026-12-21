import { useEffect } from 'react';
import { Navigate } from 'react-router-dom';
import { usePermisos } from '../contexts/PermisosContext';
import { useMenuPersonalStore } from '../store/menuPersonalStore';
import { SCREENS } from '../registry/screenCatalog';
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
  const ademas = (screen.ademas || []).every((codigo) => tienePermiso(codigo));
  return ademas && (screen.permisos.length === 0 || screen.permisos.some((codigo) => tienePermiso(codigo)));
}

/**
 * Redirige al usuario a la primera página que tenga acceso
 * Evita loops infinitos cuando el usuario no tiene acceso a la primera ruta
 *
 * Nota: la resiliencia ante fallos de carga de permisos (retry + estado de
 * error) vive en PermisosContext/ProtectedRoute. Acá un set de permisos vacío
 * ya es un estado VÁLIDO (rol FICHAJE) y se redirige a /fichaje.
 */
export default function SmartRedirect() {
  const { tienePermiso, loading, initialized } = usePermisos();
  // `permiso` may list several codes separated by commas: any of them grants the route.
  const puedeVer = (permiso) => permiso.split(',').some((codigo) => tienePermiso(codigo));
  const inicio = useMenuPersonalStore((s) => s.inicio);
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

  // Lista de rutas en orden de prioridad con sus permisos requeridos
  const rutas = [
    // Publicaciones ML is the default landing; /productos stays reachable by URL only.
    { path: '/ml-publicaciones', permiso: 'productos.ver,ml_ops.ver' },
    { path: '/tienda', permiso: 'productos.ver_tienda' },
    // The old ML dashboard now redirects to the board's ML view (vpf-pdf-metricas L26 A): land there directly.
    { path: '/metricas-ml?canal=ml', permiso: 'ventas_ml.ver_dashboard' },
    // The old Ventas por fuera dashboard is now the board's canal=fuera view (ODD vpf-metricas-canal-fe S4).
    { path: '/metricas-ml?canal=fuera', permiso: 'ventas_fuera.ver_metricas_pdf' },
    // The restored old dashboard (ODD vpf-operaciones S4).
    { path: '/dashboard-ventas-fuera', permiso: 'ventas_fuera.ver_dashboard' },
    { path: '/dashboard-tienda-nube', permiso: 'ventas_tn.ver_dashboard' },
    { path: '/ultimos-cambios', permiso: 'productos.ver_auditoria' },
    { path: '/auditoria-stock', permiso: 'ml_publicaciones.ver_auditoria_stock' },
    { path: '/calculos', permiso: 'reportes.ver_calculadora' },
    // The page also needs notificaciones.ver (`ademas`, like its route): without it the route bounces back here.
    { path: '/notificaciones', permiso: 'reportes.ver_notificaciones', ademas: ['notificaciones.ver'] },
    { path: '/admin', permiso: 'admin.ver_panel' },
    { path: '/gestion-pm', permiso: 'admin.gestionar_pms' },
    { path: '/mla-banlist', permiso: 'admin.gestionar_mla_banlist' },
    { path: '/items-sin-mla', permiso: 'admin.ver_items_sin_mla' },
    { path: '/pedidos-preparacion', permiso: 'ordenes.ver_preparacion' },
    { path: '/rma', permiso: 'rma.ver' },
    { path: '/claims', permiso: 'rma.ver' },
    { path: '/seguimiento-envios', permiso: 'seguimiento_envios.ver' },
    { path: '/rrhh/empleados', permiso: 'rrhh.ver' },
    { path: '/administracion/proveedores', permiso: 'administracion.ver_proveedores' },
    { path: '/dashboard-tplink', permiso: 'dashboard_tplink.ver' },
  ];

  // Buscar la primera ruta a la que tenga acceso
  for (const ruta of rutas) {
    if (puedeVer(ruta.permiso) && (ruta.ademas || []).every((codigo) => tienePermiso(codigo))) {
      return <Navigate to={ruta.path} replace />;
    }
  }

  // User has zero permissions but is authenticated → likely FICHAJE role → redirect to /fichaje
  const token = localStorage.getItem('token');
  if (token) {
    return <Navigate to="/fichaje" replace />;
  }

  // Not authenticated at all
  return <Navigate to="/login" replace />;
}
