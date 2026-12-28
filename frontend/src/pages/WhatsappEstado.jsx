import { useCallback, useEffect, useState } from 'react';
import { QrCode, RotateCw } from 'lucide-react';
import api from '../services/api';
import { textoSondeo, textoWaha, textoWebhook } from '../utils/whatsappEstado';
import VincularCelular from '../components/whatsappVincular/VincularCelular';
import { useLineasVinculables } from '../components/whatsappVincular/useLineasVinculables';
import styles from './WhatsappEstado.module.css';

/**
 * "Estado de WhatsApp" (whatsapp.config): each line's health, so the owner can confirm the WAHA webhook after deploying
 * it. It reads `GET /whatsapp/estado`; the one thing done from here is linking an unlinked phone ("Vincular celular").
 */

// Buenos Aires is UTC-3 all year (no daylight saving): computed by hand so every browser and ICU build agrees.
const BUENOS_AIRES_MS = -3 * 60 * 60 * 1000;
const dos = (n) => String(n).padStart(2, '0');

/** What to say of the phone connected to a line, when it is not the line's; null when there is nothing to say. */
function avisoDe(v) {
  if (v?.estado === 'falta_numero') return 'Hay un celular conectado, pero falta escribir el número de la línea';
  if (v?.estado !== 'otro_numero') return null;
  return v.puede ? 'El celular conectado tiene otro número' : 'El celular conectado tiene otro número. Desvinculalo en ese celular, en Dispositivos vinculados';
}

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
  const { lineas: vinculables, fallo: sinVinculos, releer } = useLineasVinculables();
  const [vinculando, setVinculando] = useState(null);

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

  const actualizar = useCallback(() => {
    setVersion((v) => v + 1);
    releer();
  }, [releer]);
  const vincular = (l) => {
    const v = vinculables.find((x) => x.phone_id === l.phone_id);
    const texto = avisoDe(v);
    const aviso = texto && <span className={styles.sesion}>{texto}</span>;
    if (v?.puede)
      return (
        <>
          {aviso}
          <button type="button" className={`btn-tesla outline-subtle-primary sm ${styles.vincular}`} aria-label={`Vincular celular de ${l.linea}`} onClick={() => setVinculando(v)}>
            <QrCode size={14} aria-hidden="true" /> Vincular celular
          </button>
        </>
      );
    return aviso;
  };

  return (
    <div className={styles.pagina}>
      <header className={styles.encabezado}>
        <div className={styles.crece}>
          <h1>Estado de WhatsApp</h1>
          <p className={styles.bajada}>
            Cada línea con su conexión en WAHA, si el webhook mandó avisos en la última media hora y cómo la lee Pricing. Con el webhook andando,
            los mensajes llegan al instante y la línea se revisa cada 30 minutos; sin webhook, cada 5.
          </p>
        </div>
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={actualizar} disabled={cargando}>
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
                <th scope="col">Webhook</th>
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
                    {vincular(l)}
                  </td>
                  <td data-label="Cómo se lee">
                    <span className={tonoSondeo(l.sondeo)}>{textoSondeo(l.sondeo)}</span>
                  </td>
                  <td data-label="Webhook">
                    <span data-webhook className={l.webhook_reciente ? styles.bien : styles.alerta}>
                      {textoWebhook(l.webhook_reciente)}
                    </span>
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
      {sinVinculos && <p className={styles.sesion}>No se pudo leer si hay celulares para vincular. Tocá Actualizar.</p>}
      {vinculando && <VincularCelular linea={vinculando} onCerrar={() => setVinculando(null)} onCambio={actualizar} />}
    </div>
  );
}
