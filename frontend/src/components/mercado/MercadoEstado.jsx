/**
 * MercadoEstado — the Nubimetrics integration's panel for admins (`nubimetrics.config`, owner L4/L7): turn it on or
 * off without a deploy, set the requests per day and per hour, and see the requests of the last 7 days and the limit
 * Nubimetrics stated when it refused. Nubimetrics publishes no limits and answers no support, so the integration
 * turns itself off on any refusal and an admin turns it back on here.
 */
import { useEffect, useState } from 'react';
import { Power, Save } from 'lucide-react';
import { nubimetricsAPI } from '../../services/api';
import { entero, mensajeDeError } from './mercadoFormato';
import styles from './MercadoEstado.module.css';

const FECHA = new Intl.DateTimeFormat('es-AR', { weekday: 'short', day: 'numeric', month: 'numeric', timeZone: 'UTC' });

export default function MercadoEstado() {
  const [estado, setEstado] = useState(null);
  const [cupos, setCupos] = useState({ dia: '', hora: '', usuario: '' });
  const [error, setError] = useState(null);
  const [guardando, setGuardando] = useState(false);

  const aplicar = (data) => {
    setEstado(data);
    setCupos({
      dia: String(data.llamadas_por_dia),
      hora: String(data.llamadas_por_hora),
      usuario: String(data.consultas_por_usuario_hora),
    });
    setError(null);
  };

  useEffect(() => {
    let vigente = true;
    nubimetricsAPI
      .estado()
      .then(({ data }) => vigente && aplicar(data))
      .catch((e) => vigente && setError(mensajeDeError(e) || 'No se pudo leer el estado de Nubimetrics.'));
    return () => {
      vigente = false;
    };
  }, []);

  const guardar = async (activo) => {
    const dia = Number(cupos.dia);
    const hora = Number(cupos.hora);
    const usuario = Number(cupos.usuario);
    const entre = (n, max) => Number.isInteger(n) && n >= 1 && n <= max;
    if (!entre(dia, 10000) || !entre(hora, 1000) || !entre(usuario, 1000)) {
      setError('Por día va de 1 a 10000 pedidos, por hora de 1 a 1000 y las búsquedas por usuario de 1 a 1000.');
      return;
    }
    setGuardando(true);
    try {
      const { data } = await nubimetricsAPI.guardarEstado({
        activo,
        llamadas_por_dia: dia,
        llamadas_por_hora: hora,
        consultas_por_usuario_hora: usuario,
      });
      aplicar(data);
    } catch (e) {
      setError(mensajeDeError(e) || 'No se pudo guardar.');
    } finally {
      setGuardando(false);
    }
  };

  if (!estado) {
    return (
      <section className={styles.panel} aria-label="Estado de Nubimetrics">
        <h2 className={styles.titulo}>Nubimetrics</h2>
        <p className={error ? styles.error : styles.secundario}>{error || 'Cargando…'}</p>
      </section>
    );
  }

  return (
    <section className={styles.panel} aria-label="Estado de Nubimetrics">
      <div className={styles.cabecera}>
        <h2 className={styles.titulo}>Nubimetrics</h2>
        <span className={`${styles.chip} ${estado.activo ? styles.prendido : styles.apagado}`}>
          {estado.activo ? 'Prendido' : 'Apagado'}
        </span>
        {!estado.configurado && <span className={`${styles.chip} ${styles.apagado}`}>Sin clave en el servidor</span>}
        <button
          type="button"
          className={`btn-tesla sm ${estado.activo ? 'outline-subtle-danger' : 'outline-subtle-success'}`}
          onClick={() => guardar(!estado.activo)}
          disabled={guardando}
        >
          <Power size={16} aria-hidden="true" /> {estado.activo ? 'Apagar' : 'Prender'}
        </button>
      </div>

      {estado.motivo_apagado && (
        <p className={styles.motivo} role="status">
          Se apagó solo: {estado.motivo_apagado}
        </p>
      )}

      <div className={styles.fila}>
        <dl className={styles.datos}>
          <div>
            <dt>Hoy</dt>
            <dd>
              {entero(estado.usadas_hoy)} / {entero(estado.llamadas_por_dia)}
            </dd>
          </div>
          <div>
            <dt>Esta hora</dt>
            <dd>
              {entero(estado.usadas_esta_hora)} / {entero(estado.llamadas_por_hora)}
            </dd>
          </div>
          <div>
            <dt>Límite informado por Nubimetrics</dt>
            <dd>{estado.limite_aprendido || 'Ninguno todavía'}</dd>
          </div>
        </dl>

        <form
          className={styles.cupos}
          noValidate
          onSubmit={(event) => {
            event.preventDefault();
            guardar(estado.activo);
          }}
        >
          <label>
            <span>Pedidos por día</span>
            <input
              className={styles.inputCupo}
              type="number"
              min={1}
              max={10000}
              value={cupos.dia}
              onChange={(e) => setCupos((c) => ({ ...c, dia: e.target.value }))}
            />
          </label>
          <label>
            <span>Pedidos por hora</span>
            <input
              className={styles.inputCupo}
              type="number"
              min={1}
              max={1000}
              value={cupos.hora}
              onChange={(e) => setCupos((c) => ({ ...c, hora: e.target.value }))}
            />
          </label>
          <label>
            <span>Búsquedas nuevas por usuario por hora</span>
            <input
              className={styles.inputCupo}
              type="number"
              min={1}
              max={1000}
              value={cupos.usuario}
              onChange={(e) => setCupos((c) => ({ ...c, usuario: e.target.value }))}
            />
          </label>
          <button type="submit" className="btn-tesla outline-subtle-primary sm" disabled={guardando}>
            <Save size={16} aria-hidden="true" /> Guardar
          </button>
        </form>
      </div>

      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}

      <table className={styles.uso} aria-label="Pedidos de los últimos 7 días">
        <thead>
          <tr>
            {estado.uso.map((d) => (
              <th key={d.fecha} scope="col">
                {FECHA.format(new Date(`${d.fecha}T00:00:00Z`))}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            {estado.uso.map((d) => (
              <td key={d.fecha}>
                {entero(d.llamadas)}
                {d.fallidas > 0 && <span className={styles.fallidas}>{`${d.fallidas} con error`}</span>}
              </td>
            ))}
          </tr>
        </tbody>
      </table>
      <p className={styles.secundario}>
        Cuenta cada pedido a Nubimetrics (abrir la sesión, la consulta y cada reintento). El Claude del dueño usa la
        misma cuenta de Nubimetrics: lo que consulte por ahí no aparece acá, pero cuenta para el límite de ellos.
      </p>
    </section>
  );
}
