import { useId, useState } from 'react';
import ModalTesla from '../ModalTesla';
import { leerArchivoInvitacion, leerInvitacion } from './invitacion';
import styles from './Calendario.module.css';

/**
 * "Pegar o arrastrar invitación": the person pastes a Google Calendar / Meet invite (read as soon as it is pasted),
 * types it and taps "Leer invitación", drops the text or Google's invite.ics, or picks the .ics file. What is read goes
 * to `onLeido(borrador)`, which opens the "Nuevo evento" form filled in; nothing is saved here. Unreadable input
 * stays with the reason.
 */
export default function InvitacionModal({ hoy, onCerrar, onLeido }) {
  const id = useId();
  const [texto, setTexto] = useState('');
  const [error, setError] = useState(null);
  const [encima, setEncima] = useState(false);

  const usar = (resultado) => {
    if (resultado.ok) onLeido(resultado.borrador);
    else setError(resultado.error);
  };
  const leerTexto = (valor) => usar(leerInvitacion(valor, hoy));
  const leerArchivo = async (archivo) => usar(await leerArchivoInvitacion(archivo));

  const alPegar = (e) => {
    const pegado = e.clipboardData?.getData('text') ?? '';
    if (!pegado.trim()) return;
    // The paste is put in by hand so the box's change does not wipe the reason of a refused paste.
    e.preventDefault();
    const { selectionStart = texto.length, selectionEnd = texto.length } = e.target;
    setTexto(texto.slice(0, selectionStart) + pegado + texto.slice(selectionEnd));
    leerTexto(pegado);
  };
  const alSoltar = (e) => {
    e.preventDefault();
    setEncima(false);
    const archivo = e.dataTransfer?.files?.[0];
    if (archivo) {
      leerArchivo(archivo);
      return;
    }
    const soltado = e.dataTransfer?.getData('text/plain') ?? '';
    setTexto(soltado);
    leerTexto(soltado);
  };

  const pie = (
    <div className={styles.pie}>
      <div className={styles.pieDerecha}>
        <button type="button" className="btn-tesla ghost" onClick={onCerrar}>
          Cancelar
        </button>
        <button type="button" className="btn-tesla outline-subtle-primary" onClick={() => leerTexto(texto)} disabled={!texto.trim()}>
          Leer invitación
        </button>
      </div>
    </div>
  );

  return (
    <ModalTesla isOpen onClose={onCerrar} title="Pegar o arrastrar invitación" size="md" closeOnOverlay={false} footer={pie}>
      <div
        role="region"
        aria-label="Soltá acá la invitación"
        className={`${styles.zonaInvitacion} ${encima ? styles.zonaInvitacionActiva : ''}`}
        onDragOver={(e) => {
          e.preventDefault();
          setEncima(true);
        }}
        onDragLeave={() => setEncima(false)}
        onDrop={alSoltar}
      >
        <p className={styles.nota}>
          Copiá la invitación de Google Calendar o Meet y pegala acá, o arrastrá el archivo <strong>invite.ics</strong> del mail.
          Antes de guardar vas a ver el evento para revisarlo.
        </p>
        <div className={styles.campo}>
          <label htmlFor={`${id}-texto`}>Texto de la invitación</label>
          <textarea
            id={`${id}-texto`}
            className={`${styles.texto} ${styles.textoInvitacion}`}
            value={texto}
            placeholder={'Meet Gauss - MG\nLunes, 21 de diciembre · 15:00 – 16:00\nZona horaria: Hora estándar de Argentina - Córdoba'}
            onPaste={alPegar}
            onChange={(e) => {
              setTexto(e.target.value);
              setError(null);
            }}
          />
        </div>
        <label className={styles.archivoInvitacion}>
          <span className="btn-tesla ghost sm">Elegir archivo .ics</span>
          <input
            type="file"
            accept=".ics,text/calendar"
            className={styles.oculto}
            onChange={(e) => {
              const archivo = e.target.files?.[0];
              e.target.value = '';
              if (archivo) leerArchivo(archivo);
            }}
          />
        </label>
      </div>
      {error && (
        <p className={styles.formError} role="alert">
          {error}
        </p>
      )}
    </ModalTesla>
  );
}
