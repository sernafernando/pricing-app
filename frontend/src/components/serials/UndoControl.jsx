import { useState } from 'react';
import { Undo2 } from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import useRecepcionDeposito from '../../hooks/useRecepcionDeposito';
import table from '../compras/TabRecepcionDeposito.module.css';
import ModalTesla from '../ModalTesla';
import { mensajeError } from '../ventasFueraPdf/formato';
import { units } from './format';
import styles from './Serials.module.css';

/** Undoing the count of a purchase whose units have serials: all of them come out together, with a permission of its
 * own. Without serials yet, the usual undo, which the header only offers once it is controlled. `undoAll(loaded)`: how an
 * order made in Pricing is undone. */
export default function UndoControl({ orderId, state, serials, counted, undoAll, onDone, onFailed }) {
  const { tienePermiso } = usePermisos();
  const { revertirControl, undoControlWithSerials } = useRecepcionDeposito();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const { loaded, products } = serials;

  const run = async (undo) => {
    setBusy(true);
    try {
      await undo();
      setAsking(false);
      onDone();
    } catch (err) {
      // Somebody may have loaded or taken out one meanwhile: the purchase is read again, with the reason in sight.
      setAsking(false);
      onFailed(mensajeError(err, 'No se pudo deshacer el control. Probá de nuevo.'));
    } finally {
      setBusy(false);
    }
  };

  if (loaded === 0) {
    if (state !== 'recibido' || !counted || !tienePermiso('deposito.recibir_mercaderia')) return null;
    return (
      <div className={styles.undo}>
        <button type="button" className={table.btnSecondary} disabled={busy} onClick={() => run(() => revertirControl(orderId))}>
          <Undo2 size={12} aria-hidden="true" /> Revertir control
        </button>
      </div>
    );
  }
  if (!tienePermiso('deposito.undo_control_with_serials')) {
    return (
      <p className={styles.undoNote}>
        Esta compra tiene {units(loaded, 'serie cargada', 'series cargadas')}. Deshacer su control y sacarlas todas juntas lo puede hacer un
        administrador, o quien tenga ese permiso.
      </p>
    );
  }
  const all = loaded === 1 ? 'la serie' : `las ${loaded} series`;
  return (
    <div className={styles.undo}>
      <button type="button" className={table.btnSecondary} onClick={() => setAsking(true)}>
        <Undo2 size={12} aria-hidden="true" /> Deshacer el control y sacar las series
      </button>
      <ModalTesla
        isOpen={asking}
        onClose={() => !busy && setAsking(false)}
        title="Deshacer el control y sacar las series"
        size="sm"
        footer={
          <>
            <button type="button" className="btn-tesla ghost" disabled={busy} onClick={() => setAsking(false)}>Cancelar</button>
            <button type="button" className="btn-tesla outline-subtle-danger" disabled={busy} onClick={() => run(() => (undoAll ? undoAll(loaded) : undoControlWithSerials(orderId, loaded)))}>
              {busy ? 'Sacando…' : `Sacar ${all}`}
            </button>
          </>
        }
      >
        <p><strong>{loaded === 1 ? 'Sale' : 'Salen'} {units(loaded, 'serie', 'series')} de {units(products, 'producto', 'productos')}.</strong></p>
        <p>Esas unidades dejan de estar en stock y la compra vuelve a <strong>Sin controlar</strong>: hay que contarla de nuevo.</p>
        <p>Queda en el historial quién las sacó, cuándo y cuáles eran. Se pueden volver a cargar.</p>
      </ModalTesla>
    </div>
  );
}
