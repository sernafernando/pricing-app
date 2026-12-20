import { useState } from 'react';
import { Paperclip, X } from 'lucide-react';
import styles from './Mail.module.css';
import propios from './ComposeAttachments.module.css';

// The server's limits (backend/app/services/mail/attachments.py): checked here too so a selection that does not fit
// is refused whole and said, never sent without some of its files.
export const MAX_ARCHIVOS = 10;
const BYTES_PER_MIB = 1024 * 1024;
export const MAX_BYTES = 10 * BYTES_PER_MIB;
const MAX_SIZE_LABEL = `${MAX_BYTES / BYTES_PER_MIB} MB`;

const tamano = (bytes) =>
  bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1).replace('.', ',')} MB`;

// The files attached to the mail being written: add several at once, remove one, and see the cap.
export default function ComposeAttachments({ archivos, onCambiar, deshabilitado = false }) {
  const [error, setError] = useState(null);
  const total = archivos.reduce((suma, a) => suma + a.size, 0);

  const agregar = (e) => {
    const nuevos = [...(e.target.files || [])];
    e.target.value = ''; // the same file can be chosen again after removing it
    if (nuevos.length === 0) return;
    if (archivos.length + nuevos.length > MAX_ARCHIVOS) {
      setError(`Podés adjuntar hasta ${MAX_ARCHIVOS} archivos por mail`);
    } else if (total + nuevos.reduce((suma, a) => suma + a.size, 0) > MAX_BYTES) {
      setError(`Los adjuntos superan los ${MAX_SIZE_LABEL} en total`);
    } else {
      setError(null);
      onCambiar([...archivos, ...nuevos]);
    }
  };

  const quitar = (indice) => {
    setError(null);
    onCambiar(archivos.filter((_, i) => i !== indice));
  };

  return (
    <div className={propios.adjuntos}>
      <div className={propios.fila}>
        <label className={`${styles.boton} ${propios.adjuntar} ${deshabilitado ? propios.deshabilitado : ''}`}>
          <Paperclip size={14} /> Adjuntar
          <input
            type="file"
            multiple
            aria-label="Adjuntar archivos"
            className={propios.oculto}
            disabled={deshabilitado}
            onChange={agregar}
          />
        </label>
        <span className={styles.secundario}>
          {archivos.length > 0 && `${archivos.length} de ${MAX_ARCHIVOS} · ${tamano(total)} · `}
          Hasta {MAX_ARCHIVOS} archivos y {MAX_SIZE_LABEL} en total
        </span>
      </div>
      {error && (
        <div role="alert" className={styles.error}>
          {error}. No se agregó ninguno de los archivos elegidos.
        </div>
      )}
      {archivos.length > 0 && (
        <ul className={propios.lista} aria-label="Adjuntos">
          {archivos.map((a, i) => (
            <li key={`${a.name}-${i}`} className={propios.archivo}>
              <span className={propios.nombre}>{a.name}</span>
              <span className={styles.secundario}>{tamano(a.size)}</span>
              <button
                type="button"
                className={styles.botonIconoFantasma}
                aria-label={`Quitar ${a.name}`}
                disabled={deshabilitado}
                onClick={() => quitar(i)}
              >
                <X size={14} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
