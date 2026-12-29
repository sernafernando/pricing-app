import { ShoppingCart } from 'lucide-react';
import { usePermisos } from '../contexts/PermisosContext';
import OrdersTab from '../components/supplierOrders/OrdersTab';
import styles from './AdministracionCompras.module.css';

/** The purchases made in Pricing (odoo-roadmap N), apart from today's Compras: only test ones until the migration. */
export default function ComprasNuevas() {
  const { tienePermiso } = usePermisos();
  return (
    <div className={styles.container}>
      <div className={styles.header}>
        <div className={styles.headerLeft}>
          <ShoppingCart size={24} />
          <h1 className={styles.title}>Administración — Compras nuevas</h1>
        </div>
        <div className={styles.headerRight}>En pruebas: solo productos y proveedores de prueba</div>
      </div>
      {tienePermiso('administracion.ver_ordenes_compra') ? (
        <OrdersTab />
      ) : (
        <div className={styles.emptyState}>No tenés permiso para ver los pedidos de compra. Contactá al administrador.</div>
      )}
    </div>
  );
}
