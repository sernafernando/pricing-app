import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import styles from '../compras/ModalPedidoDetalle.module.css';
import own from './OrderLines.module.css';

const SOON = 2000;

/** While orders are being approved, if it takes: each one is sent to Odoo in the same step. */
export default function SlowApproval({ numbers }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), SOON);
    return () => clearTimeout(timer);
  }, []);
  if (!slow) return null;
  return (
    <div className={styles.centered} role="status">
      <Loader2 size={16} className={`${styles.spin} ${own.icon}`} />
      Aprobando {numbers.join(', ')} y mandándolo a Odoo. Puede tardar hasta medio minuto. Si Odoo no contesta, queda aprobado igual.
    </div>
  );
}
