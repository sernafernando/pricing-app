import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import api from '../services/api';
import { motivo } from '../components/whatsappBandeja/formato';
import { CLASES, correr, diaCorto, hoy, lunes, minutos } from '../components/crmMiDia/formato';
import styles from '../components/crmEquipo/Equipo.module.css';

/** Columns from #2598 (owner L6): shown only when the API sends them. */
const CLIENTES = [
  { campo: 'nuevos_clientes', label: 'Nuevos clientes' },
  { campo: 'conversiones', label: 'Conversiones' },
];

/** The longest range the team listing serves (`MAX_DIAS` in services/crm_actividad.py), both ends included. */
const MAX_DIAS = 93;

// The team's total row only carries the calls (one between two sellers is on both their days, so theirs do not add up
// to it) and the response times: the other counters stay per seller. These are the columns between both.
const SIN_TOTAL = ['conversaciones', 'sin_clasificar', 'sin_responder', 'respondidas_mail', 'cerradas'];
const mediana = (valor) => (valor == null ? '—' : minutos(valor));
const manual = (dia, campo) => (dia.estado === 'cargado' ? dia[campo] ?? 0 : '—');

/** A count that needs the seller's attention when above zero: an icon with a label, not only a color. */
function Alerta({ valor }) {
  return (
    <td className={valor > 0 ? styles.alerta : undefined}>
      {valor > 0 && <AlertTriangle size={14} className={styles.icono} role="img" aria-label="Requiere atención" />}
      {valor}
    </td>
  );
}

/**
 * CRM → Equipo (D4a PR 3, crm-d4-plan.md §9 + L5): every seller's days in a range, one row per seller and day, from
 * the team listing (`GET /crm/actividad?desde&hasta`, `crm.ver_equipo`): the manual block, the calls and
 * conversations, the classes, the unclassified and unanswered counts and the median response time; nuevos clientes
 * and conversiones when the API has them. Read-only: each seller corrects their own day in Mi día.
 */
export default function CrmEquipo() {
  const tope = hoy();
  const [desde, setDesde] = useState(() => lunes(tope));
  const [hasta, setHasta] = useState(tope);
  const [equipo, setEquipo] = useState(null);
  const [vendedor, setVendedor] = useState('');
  const [error, setError] = useState(null);

  useEffect(() => {
    let vigente = true;
    setEquipo(null);
    setError(null);
    api
      .get('/crm/actividad', { params: { desde, hasta } })
      .then(({ data }) => {
        if (!vigente) return;
        setEquipo(data);
        // A seller who left the range leaves the filter too, so the list never says the range is empty.
        setVendedor((elegido) => (data.vendedores.some((v) => String(v.usuario_id) === elegido) ? elegido : ''));
      })
      .catch((e) => vigente && setError(motivo(e, 'No se pudo leer la actividad del equipo.')));
    return () => {
      vigente = false;
    };
  }, [desde, hasta]);

  // A range that ends in the future, starts after it ends or spans more than MAX_DIAS days is never asked for.
  const minDesde = correr(hasta, 1 - MAX_DIAS);
  const maxHasta = [tope, correr(desde, MAX_DIAS - 1)].sort()[0];
  const elegirDesde = (valor) => valor && valor >= minDesde && valor <= hasta && setDesde(valor);
  const elegirHasta = (valor) => valor && valor >= desde && valor <= maxHasta && setHasta(valor);

  const filas = useMemo(
    () =>
      (equipo?.vendedores ?? [])
        .filter((v) => !vendedor || String(v.usuario_id) === vendedor)
        .flatMap((v) => v.dias.map((dia) => ({ vendedor: v, dia }))),
    [equipo, vendedor],
  );
  // "Grupo Ventas (sin atribuir)": the group's incoming calls nobody is known to have answered, in the whole team's view.
  const grupo = vendedor ? [] : (equipo?.sin_atribuir ?? []);
  // crm-mail-tiempo-respuesta S1/S2: the whole team's response time per day, only with every seller in view.
  const total = vendedor ? [] : (equipo?.equipo ?? []);
  const clientes = useMemo(
    () => CLIENTES.filter((c) => equipo?.vendedores.some((v) => v.dias.some((d) => c.campo in d))),
    [equipo],
  );

  return (
    <div className={styles.pagina}>
      <header className={styles.encabezado}>
        <h1>Actividad del equipo</h1>
        <div className={styles.filtros}>
          <label className={styles.campo}>
            Desde
            <input type="date" className={styles.fecha} value={desde} min={minDesde} max={hasta} onChange={(e) => elegirDesde(e.target.value)} />
          </label>
          <label className={styles.campo}>
            Hasta
            <input type="date" className={styles.fecha} value={hasta} min={desde} max={maxHasta} onChange={(e) => elegirHasta(e.target.value)} />
          </label>
          <label className={styles.campo}>
            Vendedor
            <select className={styles.select} value={vendedor} onChange={(e) => setVendedor(e.target.value)}>
              <option value="">Todos</option>
              {(equipo?.vendedores ?? []).map((v) => (
                <option key={v.usuario_id} value={String(v.usuario_id)}>
                  {v.nombre}
                </option>
              ))}
            </select>
          </label>
        </div>
      </header>

      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}

      {!equipo && !error && (
        <p className={styles.vacio} role="status">
          Cargando…
        </p>
      )}

      {equipo && filas.length === 0 && grupo.length === 0 && total.length === 0 && <p className={styles.vacio}>No hay vendedores con días en este rango.</p>}

      {(filas.length > 0 || grupo.length > 0 || total.length > 0) && (
        <div className={`table-container-tesla ${styles.contenedor}`}>
          <table className={`table-tesla ${styles.tabla}`} aria-label="Actividad del equipo">
            <thead className="table-tesla-head">
              <tr>
                <th scope="col" className={styles.fijo}>Vendedor</th>
                <th scope="col">Día</th>
                <th scope="col">Segmento</th>
                <th scope="col">Llamadas</th>
                <th scope="col">Conversaciones</th>
                <th scope="col">Sin clasificar</th>
                <th scope="col">Sin responder</th>
                <th scope="col">Respondidas por mail</th>
                <th scope="col">Cerradas sin respuesta</th>
                <th scope="col">Respuesta WhatsApp</th>
                <th scope="col">Respuesta mail</th>
                {CLASES.map((c) => (
                  <th scope="col" key={c.tipo}>{c.label}</th>
                ))}
                {clientes.map((c) => (
                  <th scope="col" key={c.campo}>{c.label}</th>
                ))}
                <th scope="col">Reuniones / visitas</th>
                <th scope="col">Emails</th>
              </tr>
            </thead>
            <tbody className="table-tesla-body">
              {filas.map(({ vendedor: v, dia }) => (
                <tr key={`${v.usuario_id}-${dia.fecha}`}>
                  <td className={styles.fijo}>{v.nombre}</td>
                  <td>{diaCorto(dia.fecha)}</td>
                  <td className={dia.estado === 'cargado' ? undefined : styles.apagado}>
                    {dia.estado === 'cargado' ? dia.segmento : 'Sin cargar'}
                  </td>
                  <td className={dia.llamadas == null ? styles.apagado : undefined}>{dia.llamadas ?? 'Sin interno'}</td>
                  <td>{dia.conversaciones}</td>
                  <Alerta valor={dia.sin_clasificar} />
                  <Alerta valor={dia.sin_responder} />
                  <td>{dia.respondidas_mail ?? 0}</td>
                  <td>{dia.cerradas_sin_respuesta ?? 0}</td>
                  <td>{mediana(dia.mediana_respuesta_whatsapp_min)}</td>
                  <td>{mediana(dia.mediana_respuesta_mail_min)}</td>
                  {CLASES.map((c) => (
                    <td key={c.tipo}>{dia[c.contador]}</td>
                  ))}
                  {clientes.map((c) => (
                    <td key={c.campo}>{dia[c.campo] ?? 0}</td>
                  ))}
                  <td>{manual(dia, 'reuniones')}</td>
                  <td>{manual(dia, 'emails')}</td>
                </tr>
              ))}
              {grupo.map((dia) => (
                <tr key={`grupo-ventas-${dia.fecha}`}>
                  <td className={styles.fijo}>Grupo Ventas (sin atribuir)</td>
                  <td>{diaCorto(dia.fecha)}</td>
                  <td className={styles.apagado}>—</td>
                  <td>{dia.llamadas}</td>
                  <td className={styles.apagado} colSpan={9 + CLASES.length + clientes.length}>
                    Entrantes al grupo Ventas sin un interno que las atendió
                  </td>
                </tr>
              ))}
              {total.map((dia) => (
                <tr key={`equipo-${dia.fecha}`}>
                  <td className={styles.fijo}>Equipo (total)</td>
                  <td>{diaCorto(dia.fecha)}</td>
                  <td className={styles.apagado}>—</td>
                  <td title="Una llamada interna entre dos vendedores está en el día de cada uno y acá se cuenta una sola vez.">{dia.llamadas ?? 0}</td>
                  {SIN_TOTAL.map((columna) => (
                    <td key={columna} className={styles.apagado}>
                      —
                    </td>
                  ))}
                  <td>{mediana(dia.mediana_respuesta_whatsapp_min)}</td>
                  <td>{mediana(dia.mediana_respuesta_mail_min)}</td>
                  <td className={styles.apagado} colSpan={2 + CLASES.length + clientes.length}>
                    {'Llamadas: no incluye las del Grupo Ventas sin atribuir. '}
                    {dia.mail_respondidos_sin_asignar > 0
                      ? `Mail sin asignar (respondido fuera de Pricing): ${dia.mail_respondidos_sin_asignar}, mediana ${minutos(dia.mediana_respuesta_mail_sin_asignar_min)}`
                      : 'Sin mails respondidos fuera de Pricing'}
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
