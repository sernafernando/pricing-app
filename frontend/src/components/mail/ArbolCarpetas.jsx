import { Folder, Inbox, Send, Trash2 } from 'lucide-react';
import styles from './ArbolCarpetas.module.css';

const icono = (c) => {
  if (c.papelera) return Trash2;
  if (c.enviados) return Send;
  return c.nombre === 'INBOX' ? Inbox : Folder;
};

/**
 * The folder tree of my mailboxes (handoffs/mail-todas-las-carpetas-tarea.md S2): every folder the server has, in the
 * order the API gives (INBOX, Sent, then by name), nested by its hierarchy delimiter, with its unread count. With
 * several mailboxes each one heads its own folders. `activa` = {buzon_id, nombre} of the open folder.
 */
export default function ArbolCarpetas({ carpetas, buzones, activa, onElegir }) {
  const porBuzon = [];
  for (const c of carpetas) {
    const grupo = porBuzon.find((g) => g.buzonId === c.buzon_id);
    if (grupo) grupo.carpetas.push(c);
    else porBuzon.push({ buzonId: c.buzon_id, carpetas: [c] });
  }
  const varios = porBuzon.length > 1;
  return (
    <div role="group" aria-label="Carpetas del servidor" className={styles.arbol}>
      {porBuzon.map(({ buzonId, carpetas: lista }) => (
        <div key={buzonId}>
          {varios && <p className={styles.buzon}>{buzones.find((b) => b.id === buzonId)?.direccion || `Buzón ${buzonId}`}</p>}
          {lista.map((c, _, todas) => {
            const partes = c.delimitador ? c.nombre.split(c.delimitador) : [c.nombre];
            const nombre = partes[partes.length - 1];
            const hoja = (n) => (c.delimitador ? n.split(c.delimitador).pop() : n);
            const repetido = todas.filter((o) => hoja(o.nombre) === nombre).length > 1;
            const Icono = icono(c);
            const activo = Boolean(activa) && activa.buzon_id === c.buzon_id && activa.nombre === c.nombre;
            return (
              <button
                key={c.nombre}
                type="button"
                aria-label={repetido ? c.nombre : nombre}
                aria-pressed={activo}
                title={c.nombre}
                className={`${styles.carpeta} ${activo ? styles.activa : ''}`}
                style={{ '--nivel': partes.length - 1 }}
                onClick={() => onElegir(c)}
              >
                <Icono size={16} aria-hidden="true" />
                <span className={styles.nombre}>{nombre}</span>
                {c.no_leidos > 0 && (
                  <span className={styles.contador} aria-label={`${c.no_leidos} sin leer`}>
                    {c.no_leidos}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      ))}
    </div>
  );
}
