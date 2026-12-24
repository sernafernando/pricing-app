import { useEffect, useState } from 'react';
import { accionesIaAPI } from '../../services/api';
import PhoneTable from '../kit/PhoneTable';
import { etiquetaHerramienta, formatearFecha, formatearFechaCompleta } from './formato';
import styles from './PlanesPorAprobar.module.css';

const pesos = (valor) =>
  valor === null || valor === undefined
    ? '—'
    : `$ ${Number(valor).toLocaleString('es-AR', { maximumFractionDigits: 0 })}`;

const porcentaje = (valor) =>
  valor === null || valor === undefined
    ? '—'
    : `${Number(valor).toLocaleString('es-AR', { maximumFractionDigits: 2 })}%`;

const mensajeError = (err) =>
  err?.response?.data?.error?.message ||
  (typeof err?.response?.data?.detail === 'string' ? err.response.data.detail : null) ||
  'No se pudo aprobar el plan. Probá de nuevo.';

// One line per product: when a Sugerido order also loads the first Clásica, the Clásica row already has both prices, so
// the Sugerido row only adds the notes the Clásica one does not have.
const filasPorProducto = (filas) => {
  const esClasica = (f) => f.accion === 'precio_primera_clasica';
  const conClasica = new Set(filas.filter(esClasica).map((f) => f.objetivo));
  return filas
    .filter((f) => esClasica(f) || !conClasica.has(f.objetivo))
    .map((fila) => {
      const sugerido = esClasica(fila) && filas.find((f) => f.objetivo === fila.objetivo && !esClasica(f));
      const nota = sugerido && (sugerido.detalle || sugerido.aviso);
      return nota && nota !== fila.detalle ? { ...fila, notaSugerido: `Sugerido: ${nota}` } : fila;
    });
};

// What each column shows: the Sugerido row of a product that already has Clásica carries only Sugerido values.
const valores = ({ accion, despues, markup_previsto: previsto }) =>
  accion === 'tienda_sugerido'
    ? { sugerido: despues?.precio, sugeridoMarkup: despues?.markup_total }
    : {
        clasica: despues?.precio,
        markup: despues?.markup ?? previsto,
        sugerido: despues?.sugerido_precio,
        sugeridoMarkup: despues?.sugerido_markup_total,
      };

/**
 * Plans an AI proposed that need an OK before they apply (first load of the
 * Clásica price asked by someone who may not approve it). Shown only to holders of mcp.aprobar_primera_clasica: a 403
 * from the list hides the panel. Approving does not write prices: the person who
 * proposed it applies it afterwards with their own token.
 */
export default function PlanesPorAprobar() {
  const [planes, setPlanes] = useState(null);
  const [error, setError] = useState(null);
  const [aprobando, setAprobando] = useState(null);
  const [aprobados, setAprobados] = useState([]);

  useEffect(() => {
    let vigente = true;
    accionesIaAPI
      .porAprobar()
      .then(({ data }) => {
        if (vigente) setPlanes(Array.isArray(data?.items) ? data.items : []);
      })
      .catch((err) => {
        if (!vigente) return;
        if (err?.response?.status === 403) setPlanes([]);
        else setError('No se pudieron cargar los planes por aprobar.');
      });
    return () => {
      vigente = false;
    };
  }, []);

  const aprobar = (plan) => {
    setAprobando(plan.plan_id);
    setError(null);
    accionesIaAPI
      .aprobar(plan.plan_id)
      .then(() => {
        setPlanes((previos) => previos.filter((p) => p.plan_id !== plan.plan_id));
        setAprobados((previos) => [...previos, plan]);
      })
      .catch((err) => setError(mensajeError(err)))
      .finally(() => setAprobando(null));
  };

  if (error === null && (planes === null || planes.length === 0) && aprobados.length === 0) return null;

  return (
    <section className={styles.panel} aria-label="Planes por aprobar">
      <h2 className={styles.titulo}>Por aprobar</h2>
      <p className={styles.ayuda}>
        Primeras cargas de precio Clásica que propuso una IA. Revisá cada producto: al aprobar, quien lo pidió puede
        aplicarlo, junto con el Sugerido si lo pidió (nunca pisa una Clásica que ya exista).
      </p>

      {error && (
        <div className={styles.error} role="alert">
          {error}
        </div>
      )}

      {aprobados.map((plan) => (
        <p key={plan.plan_id} className={styles.aprobado} role="status">
          Plan aprobado. Avisale a {plan.usuario_nombre || `#${plan.usuario_id}`} que ya lo puede aplicar.
        </p>
      ))}

      {(planes || []).map((plan) => (
        <article key={plan.plan_id} className={styles.plan}>
          <header className={styles.planHeader}>
            <div className={styles.planDatos}>
              <span className={styles.planTitulo}>{etiquetaHerramienta(plan.tool)}</span>
              <span className={styles.secundario}>
                {plan.usuario_nombre || `#${plan.usuario_id}`} · {plan.cliente} ·{' '}
                <span title={formatearFechaCompleta(plan.created_at)}>{formatearFecha(plan.created_at)}</span> · vence{' '}
                <span title={formatearFechaCompleta(plan.expires_at)}>{formatearFecha(plan.expires_at)}</span>
              </span>
              <span className={styles.motivo}>{plan.motivo}</span>
            </div>
            <button
              type="button"
              className="btn-tesla primary sm"
              disabled={aprobando !== null || !(plan.filas || []).some((f) => f.estado === 'lista')}
              onClick={() => aprobar(plan)}
            >
              {aprobando === plan.plan_id ? 'Aprobando...' : 'Aprobar'}
            </button>
          </header>
          <PhoneTable className="table-container-tesla">
            <table className="table-tesla striped">
              <thead className="table-tesla-head">
                <tr>
                  <th>Producto</th>
                  <th>Costo</th>
                  <th>Clásica propuesta</th>
                  <th>Markup</th>
                  <th>Sugerido que resulta</th>
                  <th>Estado</th>
                </tr>
              </thead>
              <tbody className="table-tesla-body">
                {filasPorProducto(plan.filas || []).map((fila) => {
                  const { clasica, markup, sugerido, sugeridoMarkup } = valores(fila);
                  return (
                    <tr key={fila.objetivo}>
                      <td>{fila.objetivo_label || fila.objetivo}</td>
                      <td>{pesos(fila.despues?.costo)}</td>
                      <td>{pesos(clasica)}</td>
                      <td>{porcentaje(markup)}</td>
                      <td>
                        {pesos(sugerido)}
                        {sugeridoMarkup != null && (
                          <span className={styles.secundario}>{porcentaje(sugeridoMarkup)}</span>
                        )}
                      </td>
                      <td>
                        {fila.estado === 'lista' ? 'Se carga' : 'No se carga'}
                        {fila.detalle && <span className={styles.secundario}>{fila.detalle}</span>}
                        {fila.aviso && <span className={styles.secundario}>{fila.aviso}</span>}
                        {fila.tambien_cambia && (
                          <span className={styles.secundario}>También cambia: {fila.tambien_cambia}</span>
                        )}
                        {fila.notaSugerido && <span className={styles.secundario}>{fila.notaSugerido}</span>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </PhoneTable>
        </article>
      ))}
    </section>
  );
}
