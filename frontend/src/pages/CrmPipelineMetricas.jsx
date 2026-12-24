import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../services/api';
import { usePermisos } from '../contexts/PermisosContext';
import { motivo, pesos } from '../components/crmOportunidades/formato';
import styles from '../components/crmOportunidades/Metricas.module.css';
import PhoneTable from '../components/kit/PhoneTable';
import phone from '../styles/phone.module.css';

const ZONA = 'America/Argentina/Buenos_Aires';
/** The longest range the metrics API serves (MAX_MESES in services/crm_pipeline_metricas.py). */
const MAX_MESES = 12;
const MES = new Intl.DateTimeFormat('es-AR', { month: 'short', year: 'numeric', timeZone: 'UTC' });

const mesActual = () => new Intl.DateTimeFormat('en-CA', { timeZone: ZONA, year: 'numeric', month: '2-digit' }).format(new Date());
/** `mes` (YYYY-MM) moved `n` months. */
const correr = (mes, n) => {
  const d = new Date(`${mes}-15T12:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() + n);
  return d.toISOString().slice(0, 7);
};
const meses = (desde, hasta) => {
  const [a1, m1] = desde.split('-').map(Number);
  const [a2, m2] = hasta.split('-').map(Number);
  return (a2 - a1) * 12 + (m2 - m1) + 1;
};
const nombreMes = (mes) => MES.format(new Date(`${mes}-15T12:00:00Z`)).replace('.', '');
const tasa = (t) => (t == null ? '—' : `${Math.round(t * 100)} %`);

/**
 * CRM → Métricas del pipeline (D4b PR 6, crm-d4-plan.md §8b): per seller and creation month, the close rate (won over
 * closed) with its amounts, and the funnel by current stage. Your own; every seller's and the team total per month
 * with crm.ver_equipo, which may also pick one seller. At most 12 months, never a future one.
 */
export default function CrmPipelineMetricas() {
  const { tienePermiso } = usePermisos();
  const equipo = tienePermiso('crm.ver_equipo');
  const tope = mesActual();
  const [desde, setDesde] = useState(() => correr(tope, -5));
  const [hasta, setHasta] = useState(tope);
  const [vendedor, setVendedor] = useState('');
  const [vendedores, setVendedores] = useState([]);
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!equipo) return;
    api
      .get('/crm/vendedores')
      .then(({ data }) => setVendedores(data.items))
      .catch(() => setVendedores([]));
  }, [equipo]);

  useEffect(() => {
    let vigente = true;
    setDatos(null);
    setError(null);
    const params = { desde, hasta };
    if (vendedor) params.usuario_id = vendedor;
    api
      .get('/crm/pipeline/metricas', { params })
      .then(({ data }) => vigente && setDatos(data))
      .catch((e) => vigente && setError(motivo(e, 'No se pudieron leer las métricas.')));
    return () => {
      vigente = false;
    };
  }, [desde, hasta, vendedor]);

  const valido = (d, h) => d && h && d <= h && h <= tope && meses(d, h) <= MAX_MESES;
  const elegirDesde = (valor) => valido(valor, hasta) && setDesde(valor);
  const elegirHasta = (valor) => valido(desde, valor) && setHasta(valor);

  // The team total goes right under each month's sellers; a seller alone needs no total.
  const totales = datos && equipo && !vendedor ? datos.totales : [];
  const filas = !datos
    ? []
    : [
      ...datos.filas.map((f) => ({ ...f, clave: `${f.mes}-${f.usuario_id}` })),
      ...totales.map((t) => ({ ...t, vendedor: 'Equipo', clave: `${t.mes}-equipo`, total_equipo: true })),
      ].sort((a, b) => a.mes.localeCompare(b.mes) || Number(Boolean(a.total_equipo)) - Number(Boolean(b.total_equipo)));
  const usadas = new Set(filas.flatMap((f) => f.por_etapa.map((e) => e.etapa_id)));
  const etapas = (datos?.etapas ?? []).filter((e) => usadas.has(e.id)).sort((a, b) => a.orden - b.orden);

  return (
    <div className={`${styles.pagina} ${phone.screen}`}>
      <header className={styles.encabezado}>
        <div>
          <h1>Métricas del pipeline</h1>
          <p className={styles.nota}>
            Por mes de alta de la oportunidad. <Link className={styles.enlace} to="/crm/oportunidades">
              Ver el tablero
            </Link>
          </p>
        </div>
        <div className={styles.filtros}>
          <label className={styles.campo}>
            Desde
            <input type="month" className={styles.mes} value={desde} max={hasta} onChange={(e) => elegirDesde(e.target.value)} />
          </label>
          <label className={styles.campo}>
            Hasta
            <input type="month" className={styles.mes} value={hasta} min={desde} max={tope} onChange={(e) => elegirHasta(e.target.value)} />
          </label>
          {equipo && (
            <label className={styles.campo}>
              Vendedor
              <select className={styles.select} value={vendedor} onChange={(e) => setVendedor(e.target.value)}>
                <option value="">Todos</option>
                {vendedores.map((v) => (
                  <option key={v.usuario_id} value={String(v.usuario_id)}>
                    {v.nombre}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </header>

      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      {!datos && !error && (
        <p role="status" className={styles.nota}>
          Cargando…
        </p>
      )}
      {datos && filas.length === 0 && <p className={styles.nota}>No hay oportunidades creadas en estos meses.</p>}

      {filas.length > 0 && (
        <>
          <PhoneTable className={styles.contenedor} fixed={2}>
            <table className={styles.tabla} aria-label="Tasa de cierre">
              <thead>
                <tr>
                  {['Mes', 'Vendedor', 'Oportunidades', 'Abiertas', 'Ganadas', 'Perdidas', 'Tasa de cierre', 'Monto total', 'Ganado', 'Ponderado abierto'].map(
                    (t) => (
                      <th key={t} scope="col">
                        {t}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {filas.map((f) => (
                  <tr key={f.clave} className={f.total_equipo ? styles.total : undefined}>
                    <td>{nombreMes(f.mes)}</td>
                    <td>{f.vendedor}</td>
                    <td>{f.total}</td>
                    <td>{f.abiertas}</td>
                    <td>{f.ganadas}</td>
                    <td>{f.perdidas}</td>
                    <td>{tasa(f.tasa_cierre)}</td>
                    <td>{pesos(f.monto_total)}</td>
                    <td>{pesos(f.monto_ganado)}</td>
                    <td>{pesos(f.monto_ponderado_abierto)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </PhoneTable>

          <h2 className={styles.subtitulo}>Embudo por etapa</h2>
          <p className={styles.nota}>Cuántas oportunidades hay hoy en cada etapa, y por cuánto, según el mes en que se crearon.</p>
          <PhoneTable className={styles.contenedor} fixed={2}>
            <table className={styles.tabla} aria-label="Embudo por etapa">
              <thead>
                <tr>
                  <th scope="col">Mes</th>
                  <th scope="col">Vendedor</th>
                  {etapas.map((e) => (
                    <th key={e.id} scope="col">
                      {e.nombre}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {filas.map((f) => {
                  const porEtapa = new Map(f.por_etapa.map((e) => [e.etapa_id, e]));
                  return (
                    <tr key={f.clave} className={f.total_equipo ? styles.total : undefined}>
                      <td>{nombreMes(f.mes)}</td>
                      <td>{f.vendedor}</td>
                      {etapas.map((e) => {
                        const celda = porEtapa.get(e.id);
                        return <td key={e.id}>{celda ? `${celda.cantidad} · ${pesos(celda.monto)}` : '—'}</td>;
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </PhoneTable>
        </>
      )}
    </div>
  );
}
