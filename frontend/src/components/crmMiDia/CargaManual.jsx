import { useState } from 'react';
import api from '../../services/api';
import { motivo } from '../whatsappBandeja/formato';
import styles from './MiDia.module.css';

const desdeDia = (dia) => ({
  segmento: dia?.segmento ?? 'CF',
  reuniones: String(dia?.reuniones ?? 0),
  emails: String(dia?.emails ?? 0),
  observaciones: dia?.observaciones ?? '',
});

/**
 * What no system sees (plan §9, L4): meetings and visits, emails sent and notes; `PUT /crm/actividad/{fecha}`.
 * Mounted per day (keyed by `fecha`) once the day is read, so it starts from the saved values.
 */
export default function CargaManual({ fecha, dia, editable, onGuardado }) {
  const [valores, setValores] = useState(() => desdeDia(dia));
  const [estado, setEstado] = useState(null);

  const cambiar = (campo) => (e) => setValores((v) => ({ ...v, [campo]: e.target.value }));

  const guardar = async (e) => {
    e.preventDefault();
    setEstado({ guardando: true });
    try {
      const { data } = await api.put(`/crm/actividad/${fecha}`, {
        segmento: valores.segmento,
        reuniones: Number(valores.reuniones) || 0,
        emails: Number(valores.emails) || 0,
        observaciones: valores.observaciones.trim() || null,
      });
      onGuardado(data);
      setEstado({ ok: true });
    } catch (error) {
      setEstado({ error: motivo(error, 'No se pudo guardar el día.') });
    }
  };

  return (
    <section className={styles.manual} aria-label="Carga manual">
      <h2>Carga manual</h2>
      <form onSubmit={guardar} className={styles.formManual}>
        <label className={styles.campo}>
          Segmento
          <select className={styles.select} value={valores.segmento} onChange={cambiar('segmento')} disabled={!editable}>
            <option value="CF">CF</option>
            <option value="CORPO">CORPO</option>
          </select>
        </label>
        <label className={styles.campo}>
          Reuniones / visitas
          <input className={styles.numero} type="number" min="0" value={valores.reuniones} onChange={cambiar('reuniones')} disabled={!editable} />
        </label>
        <label className={styles.campo}>
          Emails
          <input className={styles.numero} type="number" min="0" value={valores.emails} onChange={cambiar('emails')} disabled={!editable} />
        </label>
        <label className={`${styles.campo} ${styles.ancho}`}>
          Observaciones
          <textarea className={styles.textarea} rows={2} maxLength={2000} value={valores.observaciones} onChange={cambiar('observaciones')} disabled={!editable} />
        </label>
        <div className={styles.guardar}>
          <button type="submit" className="btn-tesla outline-subtle-primary sm" disabled={!editable || estado?.guardando}>
            Guardar
          </button>
          {estado?.ok && <span className={styles.apagado}>Guardado</span>}
          {estado?.error && <span className={styles.error}>{estado.error}</span>}
        </div>
      </form>
    </section>
  );
}
