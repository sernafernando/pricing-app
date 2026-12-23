import { useEffect, useState } from 'react';
import { Play } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import styles from './ClientesResumen.module.css';

const URL = '/ml-metricas/board/clientes/llamadas';
const ZONA = 'America/Argentina/Buenos_Aires';
const FECHA = new Intl.DateTimeFormat('es-AR', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: ZONA });
const HORA = new Intl.DateTimeFormat('es-AR', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: ZONA });
const CANAL = { llamada: 'por llamada', whatsapp: 'por WhatsApp' };

const fecha = (iso) => FECHA.format(new Date(iso));
const fechaHora = (iso) => `${fecha(iso)} ${HORA.format(new Date(iso))}`;
const siNo = (value) => (value ? 'Sí' : 'No');
const duracion = (segundos) => `${Math.floor(segundos / 60)}:${String(segundos % 60).padStart(2, '0')}`;
const dias = (n) => `${n} ${n === 1 ? 'día' : 'días'} sin contacto`;

function UltimoContacto({ data }) {
  if (!data.ultimo_contacto) return <p className={styles.message}>Sin contacto registrado</p>;
  return (
    <dl className={styles.datos}>
      <div className={styles.dato}>
        <dt>Último contacto</dt>
        <dd>{`${fecha(data.ultimo_contacto)} ${CANAL[data.ultimo_contacto_canal] ?? ''}`.trim()}</dd>
      </div>
      {data.dias_sin_contacto != null && (
        <div className={styles.dato}>
          <dt>Días sin contacto</dt>
          <dd>{dias(data.dias_sin_contacto)}</dd>
        </div>
      )}
    </dl>
  );
}

/**
 * A recorded call's player (anura stage 2): the audio comes through Pricing as a blob (the request carries the
 * session; Anura's URL never reaches the browser) and its object URL is freed when another call plays or the
 * panel closes.
 */
function useGrabacion(cliente, canal) {
  const [actual, setActual] = useState(null); // { anuraId, src } | { anuraId, cargando } | { anuraId, error }
  const src = actual?.src;
  useEffect(() => {
    setActual(null);
  }, [cliente, canal]);
  useEffect(
    () => () => {
      if (src) window.URL.revokeObjectURL(src);
    },
    [src],
  );
  const reproducir = (anuraId) => {
    setActual({ anuraId, cargando: true });
    api
      .get(`${URL}/${anuraId}/grabacion`, { params: { canal, cliente }, responseType: 'blob' })
      .then(({ data: blob }) =>
        setActual((previo) => (previo?.anuraId === anuraId ? { anuraId, src: window.URL.createObjectURL(blob) } : previo)),
      )
      .catch(() => setActual((previo) => (previo?.anuraId === anuraId ? { anuraId, error: true } : previo)));
  };
  return [actual, reproducir];
}

/**
 * A customer's Anura calls in its detail (anura-etapa1 S3, Daniela D4b): the last contact by call or WhatsApp with
 * the days since, and each real call as CRM → Llamadas shows it, newest first. Linked by the customer's phones in the backend; no number is shown.
 * Only the view's `canal` is sent (the permission), not the period: contact is the whole history. With
 * `clientes.escuchar_llamadas` a recorded call has a play button (stage 2; the backend enforces it and audits it).
 */
export default function ClienteLlamadas({ cliente, nombre, canal }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const { tienePermiso } = usePermisos();
  const puedeEscuchar = tienePermiso('clientes.escuchar_llamadas');
  const [grabacion, reproducir] = useGrabacion(cliente, canal);
  const elegida = data?.llamadas.find((llamada) => llamada.anura_id === grabacion?.anuraId);
  useEffect(() => {
    let vigente = true;
    setData(null);
    setError(false);
    api
      .get(URL, { params: { canal, cliente } })
      .then(({ data: body }) => vigente && setData(body))
      .catch(() => vigente && setError(true));
    return () => {
      vigente = false;
    };
  }, [canal, cliente]);

  if (error) {
    return (
      <p role="alert" className={styles.message}>
        No se pudieron cargar las llamadas del cliente.
      </p>
    );
  }
  if (!data) return <p className={styles.message}>Cargando llamadas…</p>;
  return (
    <>
      <UltimoContacto data={data} />
      {data.llamadas.length === 0 ? (
        <p className={styles.message}>Sin llamadas registradas.</p>
      ) : (
        <>
          {grabacion?.error && (
            <p role="alert" className={styles.message}>
              No se pudo reproducir la grabación.
            </p>
          )}
          {grabacion?.src && elegida && (
            <audio
              className={styles.audio}
              controls
              autoPlay
              src={grabacion.src}
              aria-label={`Grabación del ${fechaHora(elegida.fecha)}`}
            />
          )}
          <div className={styles.comprasScroll}>
            <table className={styles.compras} aria-label={`Llamadas de ${nombre}`}>
              <thead>
                <tr>
                  <th scope="col">Fecha y hora</th>
                  <th scope="col">Tipo</th>
                  <th scope="col">Atendida</th>
                  <th scope="col" className={styles.num}>
                    Hablado
                  </th>
                  <th scope="col">Quién</th>
                  <th scope="col">Grabada</th>
                </tr>
              </thead>
              <tbody>
                {data.llamadas.map((llamada) => (
                  <tr key={llamada.anura_id}>
                    <td className={styles.nowrap}>{fechaHora(llamada.fecha)}</td>
                    <td>
                      {llamada.entrante ? 'Entrante' : 'Saliente'}
                      {llamada.suelta && ' (tramo sin unir)'}
                    </td>
                    <td>{siNo(llamada.atendida)}</td>
                    <td className={styles.num}>{duracion(llamada.duracion_seg)}</td>
                    <td>{llamada.quien || '—'}</td>
                    <td className={styles.nowrap}>
                      {siNo(llamada.grabada)}
                      {llamada.grabada && puedeEscuchar && (
                        <button
                          type="button"
                          className={styles.reproducir}
                          aria-label={`Escuchar la grabación del ${fechaHora(llamada.fecha)}`}
                          title="Escuchar la grabación"
                          aria-pressed={grabacion?.anuraId === llamada.anura_id}
                          disabled={grabacion?.anuraId === llamada.anura_id && grabacion.cargando}
                          onClick={() => reproducir(llamada.anura_id)}
                        >
                          <Play size={14} aria-hidden="true" />
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}
