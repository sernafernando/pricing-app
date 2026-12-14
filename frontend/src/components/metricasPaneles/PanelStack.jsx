import { ChevronDown, ChevronUp, ChevronsDownUp, ChevronsUpDown, LayoutPanelTop, X } from 'lucide-react';
import { ColumnPicker } from '../kit';
import styles from './PanelStack.module.css';

/**
 * A Métricas screen's panels in the user's order (metricas-auditoria S7): each under a slim bar with its name and
 * the controls to move it up or down, fold it (only the bar stays) and remove it (it comes back from "Paneles").
 * `items` is `[{id, label, node}]`; a null `node` is a panel this screen does not show now (another channel, no
 * permission) and takes no place.
 */
export default function PanelStack({ paneles, items }) {
  const byId = Object.fromEntries(items.filter((item) => item.node).map((item) => [item.id, item]));
  const present = Object.keys(byId);
  const shown = paneles.layout.orden.filter((id) => byId[id] && paneles.isShown(id));
  return shown.map((id, i) => {
    const { label, node } = byId[id];
    const folded = paneles.isFolded(id);
    return (
      <div key={id} className={styles.panel} data-panel={id} data-folded={folded || undefined}>
        <div className={styles.bar}>
          <span className={styles.title}>{label}</span>
          <div className={styles.actions}>
            <button
              type="button"
              className={styles.action}
              aria-label={`Subir ${label}`}
              title="Subir"
              disabled={i === 0}
              onClick={() => paneles.move(id, -1, present)}
            >
              <ChevronUp size={14} aria-hidden="true" />
            </button>
            <button
              type="button"
              className={styles.action}
              aria-label={`Bajar ${label}`}
              title="Bajar"
              disabled={i === shown.length - 1}
              onClick={() => paneles.move(id, 1, present)}
            >
              <ChevronDown size={14} aria-hidden="true" />
            </button>
            <button
              type="button"
              className={styles.action}
              aria-label={folded ? `Mostrar ${label}` : `Ocultar ${label}`}
              aria-expanded={!folded}
              title={folded ? 'Mostrar' : 'Ocultar'}
              onClick={() => paneles.fold(id)}
            >
              {folded ? <ChevronsUpDown size={14} aria-hidden="true" /> : <ChevronsDownUp size={14} aria-hidden="true" />}
            </button>
            <button
              type="button"
              className={styles.action}
              aria-label={`Quitar ${label}`}
              title="Quitar (vuelve desde Paneles)"
              onClick={() => paneles.remove(id)}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        </div>
        {!folded && node}
      </div>
    );
  });
}

/** The "Paneles" button: every panel with its checkbox (shown or removed), dragged to reorder, and "Restablecer". */
export function PanelesPicker({ paneles }) {
  return (
    <ColumnPicker
      table={paneles.pickerTable}
      label="Paneles"
      icon={LayoutPanelTop}
      groupLabel="Elegir y ordenar paneles"
      onReorder={paneles.reorder}
      onReset={paneles.reset}
    />
  );
}
