import { useState } from 'react';
import { History } from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import ClasicaAutoDeleteProductModal from './ClasicaAutoDeleteProductModal';
import styles from './ClasicaAutoDeleteProductModal.module.css';

const EDIT_PERMISSION = 'productos.editar_precio_clasica';

/**
 * Opens a product's automatic Clásica deletion settings and its last deletion, with Restaurar. Only for whoever may
 * edit the Clásica price, as the server asks. Self-contained, for any product panel.
 *
 * @param {object} props
 * @param {number} props.itemId The ERP product.
 * @param {string} [props.descripcion]
 * @param {() => void} [props.onRestored] After a restore, to read the prices again.
 */
export default function ClasicaAutoDeleteButton({ itemId, descripcion, onRestored }) {
  const { tienePermiso } = usePermisos();
  const [open, setOpen] = useState(false);
  if (!tienePermiso(EDIT_PERMISSION)) return null;
  return (
    <>
      <button type="button" className={`btn-tesla outline-subtle-primary sm ${styles.abrir}`} onClick={() => setOpen(true)}>
        <History size={14} aria-hidden="true" />
        Borrado automático Clásica y restaurar
      </button>
      {open && (
        <ClasicaAutoDeleteProductModal
          itemId={itemId}
          descripcion={descripcion}
          onClose={() => setOpen(false)}
          onRestored={onRestored}
        />
      )}
    </>
  );
}
