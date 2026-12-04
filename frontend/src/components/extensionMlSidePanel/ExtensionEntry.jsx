import { Puzzle } from 'lucide-react';
import styles from './ExtensionEntry.module.css';

/**
 * The page's only, discreet entry point to the ML Side Panel guide (handoffs/extension-descarga-tarea.md S7/L3): an
 * icon named "Extensión ML Side Panel" when it is not installed, the icon with a dot when a newer version is out, and
 * just the version when it is up to date. Icon-sized so the header's action bar keeps one row.
 */
export default function ExtensionEntry({ extension, onAbrir }) {
  const { estado, instalada, ultima } = extension;
  if (estado === 'al_dia') {
    return (
      <button
        type="button"
        className={`${styles.entry} ${styles.minimo}`}
        onClick={onAbrir}
        title="Extensión ML Side Panel: al día"
        aria-label={`Extensión ML Side Panel ${instalada}, al día`}
      >
        v{instalada}
      </button>
    );
  }
  const desactualizada = estado === 'desactualizada';
  const nombre = desactualizada
    ? `Extensión ML Side Panel: hay una versión nueva${ultima ? ` (${ultima})` : ''}`
    : 'Extensión ML Side Panel';
  return (
    <button
      type="button"
      className={`${styles.entry} ${desactualizada ? styles.aviso : ''}`}
      onClick={onAbrir}
      title={nombre}
      aria-label={nombre}
    >
      <Puzzle size={16} aria-hidden="true" />
      {desactualizada && <span className={styles.punto} aria-hidden="true" />}
    </button>
  );
}
