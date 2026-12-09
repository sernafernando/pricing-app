import { useCallback, useEffect, useState } from 'react';
import { UserPlus } from 'lucide-react';
import { rrhhAPI } from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import styles from './LegajoUnificacion.module.css';

/**
 * The legajo's identity links (CRM D4 §6): its ERP vendedor (`sm_id`), the company WhatsApp lines and the Anura
 * account, saved together in one request. Reading needs `rrhh.ver` (the page's); without `rrhh.unificar` the same controls show, off and with no save.
 *
 * The vendedor and the lines hang from the legajo's user, so a legajo without one gets them off, with the reason and
 * the "Crear usuario" action (`onCrearUsuario`); the Anura account needs no user. A link another legajo holds is
 * named in its option; saving one makes the server answer 409 naming the holder, and "Mover y guardar" takes it.
 *
 * `children` renders after the lines: the room for the legajo's "WhatsApp de trabajo" field (whatsapp-vendedores
 * W3), which belongs to this same section. `recarga` changes when something outside (a new user) changed the links.
 */
export default function LegajoUnificacion({ empleadoId, puedeUnificar, onCrearUsuario, recarga = 0, children }) {
  const [datos, setDatos] = useState(null);
  const [opciones, setOpciones] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState(null);
  const [conflicto, setConflicto] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const [guardado, setGuardado] = useState(false);

  const tomar = useCallback((actual) => {
    setDatos(actual);
    setForm({
      sm_id: actual.sm_id ?? null,
      phone_ids: actual.whatsapp.map((linea) => linea.phone_id),
      anura_cuenta_id: actual.anura?.cuenta_id ?? null,
    });
  }, []);

  useEffect(() => {
    let vigente = true;
    setError(null);
    Promise.all([rrhhAPI.obtenerUnificacion(empleadoId), rrhhAPI.opcionesUnificacion()])
      .then(([actual, opts]) => {
        if (!vigente) return;
        tomar(actual.data);
        setOpciones(opts.data);
      })
      .catch((err) => {
        if (!vigente) return;
        setError(
          err?.response?.status === 403
            ? 'No tenés permiso para ver los vínculos del legajo'
            : 'No se pudieron leer los vínculos del legajo',
        );
      });
    return () => {
      vigente = false;
    };
  }, [empleadoId, recarga, tomar]);

  const cambiar = (cambio) => {
    setForm((previo) => ({ ...previo, ...cambio }));
    setGuardado(false);
    setConflicto(null);
  };
  const alternarLinea = (phoneId) =>
    cambiar({
      phone_ids: form.phone_ids.includes(phoneId)
        ? form.phone_ids.filter((id) => id !== phoneId)
        : [...form.phone_ids, phoneId],
    });

  const guardar = async (mover) => {
    setGuardando(true);
    setError(null);
    setConflicto(null);
    setGuardado(false);
    const body = !datos.usuario_id
      ? { sm_id: null, phone_ids: [], anura_cuenta_id: form.anura_cuenta_id, mover }
      : { ...form, mover };
    try {
      const { data } = await rrhhAPI.guardarUnificacion(empleadoId, body);
      tomar(data);
      setGuardado(true);
      // A move changes who holds what: read the options again so no line names its old holder.
      rrhhAPI.opcionesUnificacion().then((opts) => setOpciones(opts.data)).catch(() => {});
    } catch (err) {
      const mensaje = apiErrorMessage(err, 'No se pudieron guardar los vínculos');
      if (err?.response?.status === 409) setConflicto(mensaje);
      else setError(mensaje);
    } finally {
      setGuardando(false);
    }
  };

  if (error && !datos) return <div className={styles.error} role="alert">{error}</div>;
  if (!datos || !opciones) return <div className={styles.loading}>Cargando vínculos…</div>;

  const sinUsuario = !datos.usuario_id;
  const bloqueado = !puedeUnificar || sinUsuario;

  const deOtro = (legajo) => (legajo && legajo.empleado_id !== empleadoId ? ` — de ${legajo.legajo} ${legajo.nombre}` : '');
  const vendedores = opciones.vendedores.some((v) => v.sm_id === datos.sm_id) || datos.sm_id == null
    ? opciones.vendedores
    : [{ sm_id: datos.sm_id, nombre: datos.vendedor ?? `Vendedor ${datos.sm_id}` }, ...opciones.vendedores];

  return (
    <section className={styles.section} aria-label="Vendedor, WhatsApp y Anura">
      {sinUsuario && (
        <div className={styles.notice}>
          <span>El vendedor y las líneas de WhatsApp van en el usuario del legajo: este legajo necesita un usuario.</span>
          {puedeUnificar && onCrearUsuario && (
            <button type="button" className="btn-tesla outline sm" onClick={onCrearUsuario}>
              <UserPlus size={14} aria-hidden="true" /> Crear usuario
            </button>
          )}
        </div>
      )}

      <label className={styles.field}>
        <span className={styles.label}>Vendedor del ERP</span>
        <select
          className={styles.picker}
          value={sinUsuario ? '' : form.sm_id ?? ''}
          disabled={bloqueado}
          onChange={(e) => cambiar({ sm_id: e.target.value === '' ? null : Number(e.target.value) })}
        >
          <option value="">Sin vendedor</option>
          {vendedores.map((v) => (
            <option key={v.sm_id} value={v.sm_id}>{`${v.nombre}${deOtro(v.legajo)}`}</option>
          ))}
        </select>
      </label>

      <fieldset className={styles.lineas} disabled={bloqueado}>
        <legend className={styles.label}>Líneas de WhatsApp de la empresa</legend>
        {opciones.whatsapp.length === 0 && <span className={styles.empty}>No hay líneas activas</span>}
        {opciones.whatsapp.map((linea) => (
          <label key={linea.phone_id} className={styles.linea}>
            <input
              type="checkbox"
              checked={!sinUsuario && form.phone_ids.includes(linea.phone_id)}
              onChange={() => alternarLinea(linea.phone_id)}
            />
            <span>{linea.label}</span>
            <span className={styles.session}>{linea.session}</span>
            {deOtro(linea.legajo) && <span className={styles.owner}>{deOtro(linea.legajo)}</span>}
          </label>
        ))}
      </fieldset>

      {children}

      <label className={styles.field}>
        <span className={styles.label}>Cuenta de Anura</span>
        <select
          className={styles.picker}
          value={form.anura_cuenta_id ?? ''}
          disabled={!puedeUnificar}
          onChange={(e) => cambiar({ anura_cuenta_id: e.target.value === '' ? null : Number(e.target.value) })}
        >
          <option value="">Sin cuenta</option>
          {opciones.anura.map((cuenta) => (
            <option key={cuenta.cuenta_id} value={cuenta.cuenta_id}>
              {`${cuenta.cuenta_nombre ?? `Cuenta ${cuenta.cuenta_id}`}${deOtro(cuenta.legajo)}`}
            </option>
          ))}
        </select>
      </label>

      {error && <div className={styles.error} role="alert">{error}</div>}
      {conflicto && (
        <div className={styles.error} role="alert">
          <span>{conflicto}</span>
          <button type="button" className="btn-tesla outline sm" disabled={guardando} onClick={() => guardar(true)}>
            Mover y guardar
          </button>
        </div>
      )}

      {puedeUnificar && (
        <div className={styles.actions}>
          {guardado && <span className={styles.saved} role="status">Guardado</span>}
          <button type="button" className="btn-tesla primary sm" disabled={guardando} onClick={() => guardar(false)}>
            {guardando ? 'Guardando…' : 'Guardar vínculos'}
          </button>
        </div>
      )}
    </section>
  );
}
