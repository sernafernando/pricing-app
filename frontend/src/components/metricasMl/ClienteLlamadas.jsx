import { useEffect, useState } from 'react';
import api from '../../services/api';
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
 * A customer's Anura calls in its detail (anura-etapa1 S3, Daniela D4b): the last contact by call or WhatsApp with
 * the days since, and each call, newest first. Linked by the customer's phones in the backend; no number is shown.
 * Only the view's `canal` is sent (the permission), not the period: contact is the whole history.
 */
export default function ClienteLlamadas({ cliente, nombre, canal }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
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
        <div className={styles.comprasScroll}>
          <table className={styles.compras} aria-label={`Llamadas de ${nombre}`}>
            <thead>
              <tr>
                <th scope="col">Fecha y hora</th>
                <th scope="col">Tipo</th>
                <th scope="col">Atendida</th>
                <th scope="col" className={styles.num}>
                  Duración
                </th>
                <th scope="col">Interno</th>
                <th scope="col">Grabada</th>
              </tr>
            </thead>
            <tbody>
              {data.llamadas.map((llamada, index) => (
                <tr key={`${llamada.fecha}-${index}`}>
                  <td className={styles.nowrap}>{fechaHora(llamada.fecha)}</td>
                  <td>{llamada.entrante ? 'Entrante' : 'Saliente'}</td>
                  <td>{siNo(llamada.atendida)}</td>
                  <td className={styles.num}>{duracion(llamada.duracion_seg)}</td>
                  <td>{llamada.cuenta || '—'}</td>
                  <td>{siNo(llamada.grabada)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
