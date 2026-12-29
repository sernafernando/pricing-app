import { FileText, Package, ShoppingCart, Trash2 } from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { usePermisos } from '../contexts/PermisosContext';
import OrdersTab from '../components/supplierOrders/OrdersTab';
import ReceptionTab from '../components/supplierOrders/ReceptionTab';
import TrashTab from '../components/supplierOrders/TrashTab';
import styles from './AdministracionCompras.module.css';

const TABS = [
  { id: 'pedidos', label: 'Pedidos', Icon: FileText, permission: 'administracion.ver_ordenes_compra', Tab: OrdersTab },
  { id: 'deposito', label: 'Depósito', Icon: Package, permission: 'deposito.recibir_mercaderia', Tab: ReceptionTab },
  { id: 'papelera', label: 'Papelera', Icon: Trash2, permission: 'administracion.eliminar_compras_basura', Tab: TrashTab },
];

/** The purchases made in Pricing (odoo-roadmap N), apart from today's Compras: only test ones until the migration. */
export default function ComprasNuevas() {
  const { tienePermiso } = usePermisos();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const tabs = TABS.filter((t) => tienePermiso(t.permission));
  const active = tabs.find((t) => t.id === searchParams.get('tab')) ?? tabs[0];
  return (
    <div className={styles.container}>
      <div className={styles.header}>
        <div className={styles.headerLeft}>
          <ShoppingCart size={24} />
          <h1 className={styles.title}>Administración — Compras nuevas</h1>
        </div>
        <div className={styles.headerRight}>En pruebas: solo productos y proveedores de prueba</div>
      </div>
      {active ? (
        <>
          <nav className={styles.tabsNav} role="tablist">
            {tabs.map((tab) => (
              <button key={tab.id} type="button" role="tab" aria-selected={tab === active} className={tab === active ? styles.tabBtnActive : styles.tabBtn} onClick={() => setSearchParams({ tab: tab.id }, { replace: true })}>
                <tab.Icon size={16} /> <span>{tab.label}</span>
              </button>
            ))}
          </nav>
          <div className={styles.tabContent}><active.Tab onSerials={(purchase) => navigate(`/seriar-productos?compra=${purchase}`)} /></div>
        </>
      ) : (
        <div className={styles.emptyState}>No tenés permiso para ver los pedidos de compra. Contactá al administrador.</div>
      )}
    </div>
  );
}
