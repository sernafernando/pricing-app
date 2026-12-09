import { useEffect, useState } from 'react';
import { RotateCw } from 'lucide-react';
import api from '../services/api';
import styles from './WhatsappEstado.module.css';

/**
 * "Estado de WhatsApp" (whatsapp.config): each line's health, so the owner can confirm the WAHA webhook after deploying
 * it. Read-only: it only reads `GET /whatsapp/estado`; WhatsApp is never written from here.
 */

const WAHA = {
  WORKING: 'Conectada',
  STARTING: 'Iniciando',
  STOPPED: 'Detenida',
  SCAN_QR_CODE: 'Falta escanear el QR',
  FAILED: 'Con error',
};

const SONDEO = {
  webhook: 'Webhook: lee cada 30 min',
  cada_5_min: 'Sin webhook: lee cada 5 min',
  apagada: 'No se lee',
};

/** WAHA's session status in words, or why it is unknown. */
export const textoWaha = (waha) => (waha?.error ? waha.error : waha?.estado ? WAHA[waha.estado] ?? waha.estado : 'Sin dato');

export const textoSondeo = (sondeo) => SONDEO[sondeo] ?? sondeo;

// Buenos Aires is UTC-3 all year (no daylight saving): computed by hand so every browser and ICU build agrees.
const BUENOS_AIRES_MS = -3 * 60 * 60 * 1000;
const dos = (n) => String(n).padStart(2, '0');

/** "09/12 14:50" in Buenos Aires time (the full date in its tooltip), or "Nunca". */
function Momento({ valor }) {
  if (!valor) return <span className={styles.apagado}>Nunca</span>;
  const ba = new Date(new Date(valor).getTime() + BUENOS_AIRES_MS);
  const dia = `${dos(ba.getUTCDate())}/${dos(ba.getUTCMonth() + 1)}`;
  const hora = `${dos(ba.getUTCHours())}:${dos(ba.getUTCMinutes())}`;
  return (
    <time dateTime={valor} title={`${dia}/${ba.getUTCFullYear()} ${hora}`}>
      {`${dia} ${hora}`}
    </time>
  );
}

const tonoWaha = (waha) => (waha?.estado === 'WORKING' ? styles.bien : waha?.error || waha?.estado === 'FAILED' ? styles.mal : styles.alerta);
const tonoSondeo = (sondeo) => (sondeo === 'webhook' ? styles.bien : sondeo === 'apagada' ? styles.neutro : styles.alerta);

export default function WhatsappEstado() {
  const [lineas, setLineas] = useState(null);
  const [error, setError] = useState(false);
  const [cargando, setCargando] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let vigente = true;
    setCargando(true);
    setError(false);
    api
      .get('/whatsapp/estado')
      .then(({ data }) => vigente && setLineas(data?.lineas ?? []))
      .catch(() => vigente && setError(true))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
  }, [version]);

  return (
    <div className={styles.pagina}>
      <header className={styles.encabezado}>
        <div className={styles.crece}>
          <h1>Estado de WhatsApp</h1>
          <p className={styles.bajada}>
            Cada línea con su conexión en WAHA, el último aviso del webhook y cómo la lee Pricing. Con el webhook andando,
            los mensajes llegan al instante y la línea se revisa cada 30 minutos; sin webhook, cada 5.
          </p>
        </div>
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => setVersion((v) => v + 1)} disabled={cargando}>
          <RotateCw size={14} aria-hidden="true" /> Actualizar
        </button>
      </header>

      {error && (
        <p role="alert" className={styles.error}>
          No se pudo leer el estado de WhatsApp.
        </p>
      )}
      {lineas && lineas.length === 0 && <p className={styles.bajada}>No hay líneas de WhatsApp cargadas.</p>}
      {lineas && lineas.length > 0 && (
        <div className={styles.caja}>
          <table className={styles.tabla} aria-label="Estado de las líneas de WhatsApp">
            <thead>
              <tr>
                <th scope="col">Línea</th>
                <th scope="col">Activa</th>
                <th scope="col">Vendedor</th>
                <th scope="col">WAHA</th>
                <th scope="col">Cómo se lee</th>
                <th scope="col">Último webhook</th>
                <th scope="col">Última revisión</th>
                <th scope="col">Último mensaje</th>
              </tr>
            </thead>
            <tbody>
              {lineas.map((l) => (
                <tr key={l.phone_id}>
                  <th scope="row">
                    <span className={styles.nombre}>{l.linea}</span>
                    <span className={styles.sesion}>{l.sesion}</span>
                  </th>
                  {/* data-label: on a phone each row is a card and the cell shows its column name. */}
                  <td data-label="Activa">
                    <span data-activa className={l.activa ? styles.bien : styles.neutro}>
                      {l.activa ? 'Activa' : 'Apagada'}
                    </span>
                  </td>
                  <td data-label="Vendedor">{l.vendedor ?? <span className={styles.apagado}>Línea compartida</span>}</td>
                  <td data-label="WAHA">
                    <span className={tonoWaha(l.waha)}>{textoWaha(l.waha)}</span>
                  </td>
                  <td data-label="Cómo se lee">
                    <span className={tonoSondeo(l.sondeo)}>{textoSondeo(l.sondeo)}</span>
                  </td>
                  <td data-label="Último webhook">
                    <Momento valor={l.webhook_ultimo} />
                  </td>
                  <td data-label="Última revisión">
                    <Momento valor={l.ultimo_sondeo} />
                  </td>
                  <td data-label="Último mensaje">
                    <Momento valor={l.ultimo_mensaje} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
