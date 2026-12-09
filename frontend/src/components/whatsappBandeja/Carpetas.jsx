import { Folder, Inbox, MessagesSquare, Settings2 } from 'lucide-react';
import { BANDEJA, TODOS, conteoDe } from './organizacion';
import styles from './WhatsappBandeja.module.css';

const entradas = (carpetas) => [
  { key: TODOS, nombre: 'Todos los chats', icono: MessagesSquare },
  { key: BANDEJA, nombre: 'Bandeja de entrada', icono: Inbox },
  ...carpetas.map((c) => ({ key: c.id, nombre: c.nombre, icono: Folder })),
];

/**
 * My folders beside the chat list, like a mailbox (owner L6): every chat, the inbox (chats in none of my folders) and
 * my folders in my order, each with its chats and how many wait an answer (`conteos`, the list's `carpetas`), so a
 * chat moved out of the inbox is never lost from sight. `onOrganizar` opens the folders and flags manager.
 */
export function CarpetasRiel({ carpetas, conteos, carpeta, onCarpeta, onOrganizar }) {
  return (
    <nav className={styles.riel} aria-label="Carpetas">
      <ul className={styles.rielLista}>
        {entradas(carpetas).map(({ key, nombre, icono }) => {
          const Icono = icono;
          const conteo = key === TODOS ? null : conteoDe(conteos, key);
          const activa = carpeta === key;
          return (
            <li key={key}>
              <button
                type="button"
                className={`${styles.rielItem} ${activa ? styles.rielItemOn : ''}`}
                aria-current={activa ? 'true' : undefined}
                onClick={() => onCarpeta(key)}
              >
                <Icono size={15} aria-hidden="true" />
                <span className={styles.rielNombre}>{nombre}</span>
                {conteo && (
                  <span className={styles.rielConteos}>
                    <span className={styles.conteo}>{conteo.total}</span>
                    {conteo.sin_responder > 0 && (
                      <span className={styles.rielEspera} title={`${conteo.sin_responder} sin responder`}>
                        {conteo.sin_responder}
                      </span>
                    )}
                  </span>
                )}
              </button>
            </li>
          );
        })}
      </ul>
      <button type="button" className={styles.rielOrganizar} onClick={onOrganizar}>
        <Settings2 size={15} aria-hidden="true" />
        Carpetas y etiquetas
      </button>
    </nav>
  );
}

/** The same folders as a select, below the desktop width (the rail would take the list's room). */
export function CarpetasSelect({ carpetas, conteos, carpeta, onCarpeta, onOrganizar }) {
  const valor = (key) => String(key);
  return (
    <div className={styles.carpetaFila}>
      <select
        className={styles.carpetaSelect}
        aria-label="Carpeta"
        value={valor(carpeta)}
        onChange={(e) => {
          const elegida = entradas(carpetas).find((x) => valor(x.key) === e.target.value);
          if (elegida) onCarpeta(elegida.key);
        }}
      >
        {entradas(carpetas).map(({ key, nombre }) => {
          const conteo = key === TODOS ? null : conteoDe(conteos, key);
          return (
            <option key={key} value={valor(key)}>
              {conteo ? `${nombre} (${conteo.total})` : nombre}
            </option>
          );
        })}
      </select>
      <button type="button" className={styles.carpetaOrganizar} aria-label="Carpetas y etiquetas" onClick={onOrganizar}>
        <Settings2 size={16} aria-hidden="true" />
      </button>
    </div>
  );
}

/** A flag as a colored chip: its palette color (theme token), a dot, its name. */
export function EtiquetaChip({ etiqueta, activa = false, onClick, titulo }) {
  const clase = `${styles.etiqueta} ${styles[`color_${etiqueta.color}`] ?? ''} ${activa ? styles.etiquetaOn : ''}`;
  const contenido = (
    <>
      <span className={styles.etiquetaPunto} aria-hidden="true" />
      {etiqueta.nombre}
    </>
  );
  if (!onClick) {
    return (
      <span className={clase} title={titulo}>
        {contenido}
      </span>
    );
  }
  return (
    <button type="button" className={clase} aria-pressed={activa} title={titulo} onClick={onClick}>
      {contenido}
    </button>
  );
}
