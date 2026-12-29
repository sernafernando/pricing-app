/**
 * TacticalConfirmarSinMonto — before creating a tactical whose per-unit invoice lines left products without an amount
 * (owner 2026-12-29): it names them and lets the user go on. Same dialog behavior as TacticalConfirmarEdicion, which
 * tells the same on an edit.
 */
import { useFocoAtrapado } from '../sellOut/useFocoAtrapado';
import ProductosSinMonto from './ProductosSinMonto';
import styles from './TacticalDescartar.module.css';

export default function TacticalConfirmarSinMonto({ codigos, enviando, onSeguir, onCrear }) {
  const foco = useFocoAtrapado();
  return (
    <div className={styles.overlay}>
      <div
        ref={foco.ref}
        className={styles.dlg}
        role="dialog"
        aria-modal="true"
        aria-labelledby="tactical-sin-monto"
        onKeyDown={(e) => {
          if (e.key === 'Escape') onSeguir();
          else foco.onKeyDown(e);
        }}
      >
        <h3 id="tactical-sin-monto">Hay productos sin monto</h3>
        <ProductosSinMonto codigos={codigos} />
        <div className={styles.dlgRow}>
          <button type="button" className={styles.ghost} data-foco-inicial onClick={onSeguir}>
            Seguir editando
          </button>
          <button type="button" className={styles.primary} onClick={onCrear} disabled={enviando}>
            {enviando ? 'Creando…' : 'Crear igual'}
          </button>
        </div>
      </div>
    </div>
  );
}
