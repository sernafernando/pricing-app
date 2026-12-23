import { Folder, Inbox, MessagesSquare, PanelLeftClose, PanelLeftOpen, Settings2 } from 'lucide-react';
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
 * Folded (`plegada`, owner 22/12) it is a thin rail of icons: each folder keeps its name on hover and for screen
 * readers, and the chats waiting an answer as a badge; `onPlegar` folds or unfolds it.
 */
export function CarpetasRiel({ carpetas, conteos, carpeta, onCarpeta, onOrganizar, plegada = false, onPlegar }) {
  const Plegar = plegada ? PanelLeftOpen : PanelLeftClose;
  return (
    <nav className={`${styles.riel} ${plegada ? styles.rielPlegado : ''}`} aria-label="Carpetas">
      {onPlegar && (
        <button
          type="button"
          className={styles.rielPlegar}
          aria-label={plegada ? 'Desplegar carpetas' : 'Plegar carpetas'}
          title={plegada ? 'Desplegar carpetas' : 'Plegar carpetas'}
          aria-expanded={!plegada}
          onClick={onPlegar}
        >
          <Plegar size={16} aria-hidden="true" />
        </button>
      )}
      <ul className={styles.rielLista}>
        {entradas(carpetas).map(({ key, nombre, icono }) => {
          const Icono = icono;
          const conteo = key === TODOS ? null : conteoDe(conteos, key);
          const activa = carpeta === key;
          const espera = conteo?.sin_responder > 0 ? conteo.sin_responder : 0;
          return (
            <li key={key}>
              <button
                type="button"
                className={`${styles.rielItem} ${activa ? styles.rielItemOn : ''}`}
                aria-current={activa ? 'true' : undefined}
                aria-label={plegada ? nombre : undefined}
                title={plegada ? (espera ? `${nombre}: ${espera} sin responder` : nombre) : undefined}
                onClick={() => onCarpeta(key)}
              >
                <Icono size={15} aria-hidden="true" />
                {plegada ? (
                  espera > 0 && (
                    <span className={styles.rielEsperaPlegada} aria-hidden="true">
                      {espera}
                    </span>
                  )
                ) : (
                  <>
                    <span className={styles.rielNombre}>{nombre}</span>
                    {conteo && (
                      <span className={styles.rielConteos}>
                        <span className={styles.conteo}>{conteo.total}</span>
                        {espera > 0 && (
                          <span className={styles.rielEspera} title={`${espera} sin responder`}>
                            {espera}
                          </span>
                        )}
                      </span>
                    )}
                  </>
                )}
              </button>
            </li>
          );
        })}
      </ul>
      <button
        type="button"
        className={styles.rielOrganizar}
        aria-label={plegada ? 'Carpetas y etiquetas' : undefined}
        title={plegada ? 'Carpetas y etiquetas' : undefined}
        onClick={onOrganizar}
      >
        <Settings2 size={15} aria-hidden="true" />
        {!plegada && 'Carpetas y etiquetas'}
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
