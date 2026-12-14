import { useCallback, useEffect, useState } from 'react';
import { UserPlus, X } from 'lucide-react';
import { rrhhAPI } from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import styles from './LegajoUnificacion.module.css';

/**
 * The legajo's identity links (CRM D4 §6): its ERP vendedor (`sm_id`), the company WhatsApp lines and its Anura
 * internos (several per person, owner 14/12), saved together in one request. Reading needs `rrhh.ver` (the page's); without `rrhh.unificar` the same controls show, off and with no save.
 *
 * The vendedor and the lines hang from the legajo's user, so a legajo without one gets them off, with the reason and
 * the "Crear usuario" action (`onCrearUsuario`); the internos need no user. A link another legajo holds is
 * named in its option; saving one makes the server answer 409 naming the holder, and "Mover y guardar" takes it.
 * An interno is always shown by the label the server gives ("Recepción (ext. 400)"), never by its account id.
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
      anura_cuenta_ids: actual.internos.map((interno) => interno.cuenta_id),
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

  const agregarInterno = (cuentaId) => {
    if (!form.anura_cuenta_ids.includes(cuentaId)) cambiar({ anura_cuenta_ids: [...form.anura_cuenta_ids, cuentaId] });
  };
  const quitarInterno = (cuentaId) =>
    cambiar({ anura_cuenta_ids: form.anura_cuenta_ids.filter((id) => id !== cuentaId) });

  const guardar = async (mover) => {
    setGuardando(true);
    setError(null);
    setConflicto(null);
    setGuardado(false);
    const body = !datos.usuario_id
      ? { sm_id: null, phone_ids: [], anura_cuenta_ids: form.anura_cuenta_ids, mover }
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
  // Labels by account id: the options' and the legajo's own (an own interno may be missing from the options).
  const etiquetas = new Map([...datos.internos, ...opciones.internos].map((i) => [i.cuenta_id, i.nombre]));
  const disponibles = opciones.internos.filter((i) => !form.anura_cuenta_ids.includes(i.cuenta_id));

  return (
    <section className={styles.section} aria-label="Vendedor, WhatsApp e internos">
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

      <fieldset className={styles.lineas} disabled={!puedeUnificar}>
        <legend className={styles.label}>Internos</legend>
        {form.anura_cuenta_ids.length === 0 ? (
          <span className={styles.empty}>Sin internos</span>
        ) : (
          <ul className={styles.internos}>
            {form.anura_cuenta_ids.map((cuentaId) => {
              const nombre = etiquetas.get(cuentaId) ?? 'Interno sin nombre';
              return (
                <li key={cuentaId} className={styles.interno}>
                  <span>{nombre}</span>
                  <button
                    type="button"
                    className={styles.quitar}
                    aria-label={`Quitar ${nombre}`}
                    title="Quitar"
                    onClick={() => quitarInterno(cuentaId)}
                  >
                    <X size={14} aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        <select
          className={styles.picker}
          aria-label="Agregar interno"
          value=""
          onChange={(e) => e.target.value !== '' && agregarInterno(Number(e.target.value))}
        >
          <option value="">Agregar interno…</option>
          {disponibles.map((interno) => (
            <option key={interno.cuenta_id} value={interno.cuenta_id}>
              {`${interno.nombre}${deOtro(interno.legajo)}`}
            </option>
          ))}
        </select>
      </fieldset>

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
