import { useRef, useState } from 'react';
import { Check, Upload, X } from 'lucide-react';
import api from '../../services/api';
import { errorApi } from './errorApi';
import styles from './BulkMailboxLoad.module.css';

// Why a row is not created (handoffs/mail-buzones-carga-masiva-tarea.md, S3).
export const REASONS = {
  invalid_email: 'Mail inválido',
  address_exists: 'Ya existe',
  repeated_in_list: 'Repetido en la lista',
  missing_password: 'Falta la contraseña',
  unknown_domain: 'Dominio no configurado en Mail Dominios',
  name_too_long: 'Cuenta demasiado larga',
  save_failed: 'No se pudo guardar: probá de nuevo',
};

const STATUS = { ready: 'Se crea', created: 'Creado', skipped: 'No creado' };

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

/**
 * Admin → Mail → "Cargar varios" (S1-S5): paste the rows copied from the owner's Sheet (Cuenta, Mail, server, PW) or
 * upload a CSV, review which rows will be created and why the others will not, then create them. Each mailbox takes
 * its servers from its domain in Mail Dominios and is created unassigned. Passwords never come back from the server.
 */
export default function BulkMailboxLoad({ onClose, onCreated }) {
  const [text, setText] = useState('');
  const [rows, setRows] = useState(null); // the preview, or the outcome once created
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const fileInput = useRef(null);

  const ready = rows?.filter((r) => r.status === 'ready').length ?? 0;
  const created = rows?.filter((r) => r.status === 'created').length ?? 0;

  const edit = (value) => {
    setText(value);
    setRows(null);
    setDone(false);
    setError(null);
  };

  const upload = (file) => {
    if (!file) return;
    file.text().then(edit, () => setError('No se pudo leer el archivo'));
  };

  const review = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data } = await api.post('/mail/buzones/bulk/preview', { text });
      setRows(data.rows);
      setDone(false);
    } catch (err) {
      setRows(null);
      setError(errorApi(err, 'No se pudieron revisar las filas'));
    } finally {
      setBusy(false);
    }
  };

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data } = await api.post('/mail/buzones/bulk', { text });
      setRows(data.rows);
      setDone(true);
      onCreated();
    } catch (err) {
      setError(errorApi(err, 'No se pudieron crear los buzones'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={styles.carga} aria-label="Cargar varios buzones">
      <header className={styles.cabecera}>
        <div>
          <h3 className={styles.titulo}>Cargar varios buzones</h3>
          <p className={styles.secundario}>
            Columnas Cuenta, Mail y PW, en cualquier orden. El servidor sale del dominio en Mail Dominios; se crean sin
            asignar.
          </p>
        </div>
        <button type="button" className={styles.botonIcono} onClick={onClose} aria-label="Cerrar carga de varios">
          <X size={16} />
        </button>
      </header>

      <label className={styles.campo}>
        <span>Pegá las filas copiadas de la planilla, con el encabezado</span>
        <textarea
          className={styles.textarea}
          rows={6}
          value={text}
          onChange={(e) => edit(e.target.value)}
          spellCheck={false}
          autoComplete="off"
          data-1p-ignore=""
          data-lpignore="true"
        />
      </label>

      <div className={styles.acciones}>
        <button type="button" className={styles.boton} onClick={() => fileInput.current?.click()}>
          <Upload size={14} /> Subir CSV
        </button>
        <input
          ref={fileInput}
          type="file"
          accept=".csv,text/csv,text/plain"
          className={styles.archivo}
          aria-label="Subir CSV"
          tabIndex={-1}
          onChange={(e) => {
            upload(e.target.files?.[0]);
            e.target.value = ''; // the same file picked again (after fixing it) is read again
          }}
        />
        <button type="button" className={styles.boton} onClick={review} disabled={busy || !text.trim()}>
          Revisar
        </button>
        {rows && !done && (
          <button type="button" className={styles.botonPrimario} onClick={create} disabled={busy || ready === 0}>
            <Check size={14} /> Crear {plural(ready, 'buzón', 'buzones')}
          </button>
        )}
      </div>

      {error && (
        <div className={`${styles.mensaje} ${styles.error}`} role="alert">
          {error}
        </div>
      )}
      {done && (
        <div className={`${styles.mensaje} ${styles.ok}`} role="status">
          {plural(created, 'buzón creado', 'buzones creados')}, {plural(rows.length - created, 'no creado', 'no creados')}
        </div>
      )}

      {rows && (
        <table className={styles.tabla}>
          <thead>
            <tr>
              <th>Fila</th>
              <th>Dirección</th>
              <th>Nombre</th>
              <th>Resultado</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.line} className={r.status === 'skipped' ? styles.saltada : undefined}>
                <td className={styles.numero}>{r.line}</td>
                <td className={styles.direccion}>{r.address || '—'}</td>
                <td>{r.name || '—'}</td>
                <td>
                  <span className={`${styles.estado} ${styles[r.status]}`}>{STATUS[r.status]}</span>
                  {r.reason && <span className={styles.motivo}>{REASONS[r.reason] ?? r.reason}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
