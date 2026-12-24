import { useEffect, useState } from 'react';
import { ListPlus, Pencil, Plug, Plus, Save, Users, X } from 'lucide-react';
import api from '../services/api';
import PhoneTable from './kit/PhoneTable';
import styles from './PanelMailBuzones.module.css';
import { errorApi } from './mail/errorApi';
import BulkMailboxLoad from './mail/BulkMailboxLoad';
import { CAMPOS_SERVIDOR, buscarDominio, llenarDesdeDominio } from './mail/dominios';

const VACIO = {
  direccion: '',
  nombre: '',
  imap_host: '',
  imap_puerto: 993,
  smtp_host: '',
  smtp_puerto: 465,
  usuario: '',
  password: '',
};

const CAMPOS = [
  { key: 'direccion', label: 'Dirección', type: 'email' },
  { key: 'nombre', label: 'Nombre' },
  { key: 'imap_host', label: 'Servidor IMAP' },
  { key: 'smtp_host', label: 'Servidor SMTP' },
  { key: 'usuario', label: 'Usuario' },
];

const errorDe = errorApi;

// Keep the browser's and the extensions' password managers out: this form stores a mailbox's login, it is not the
// user's own sign-in (Brave hung and closed on typing here, 14/12). Chromium ignores autocomplete=off on a password
// input, so the password is a text input masked by CSS (`.secreto`).
const SIN_AUTOCOMPLETAR = { autoComplete: 'off', 'data-1p-ignore': '', 'data-lpignore': 'true', 'data-bwignore': '' };

// Admin → Mail: the company mailboxes (only mail.administrar). The password is write-only: typed on create, left
// blank on edit to keep the stored one; it is never shown.
export default function PanelMailBuzones() {
  const [buzones, setBuzones] = useState([]);
  const [usuarios, setUsuarios] = useState([]);
  const [roles, setRoles] = useState([]);
  const [form, setForm] = useState(null); // { id?, valores, dominioId?, usuarioAuto? }
  const [dominios, setDominios] = useState([]); // loaded on each "Nuevo buzón": a domain just created is there
  const [asignando, setAsignando] = useState(null); // { id, usuario_ids, rol_ids }
  const [mensaje, setMensaje] = useState(null);
  const [ocupado, setOcupado] = useState(false);
  const [bulk, setBulk] = useState(false); // "Cargar varios" (mail bulk mailbox load)

  const recargar = () =>
    api
      .get('/mail/buzones')
      .then(({ data }) => setBuzones(data || []))
      .catch((err) => setMensaje({ tipo: 'error', texto: errorDe(err, 'No se pudieron cargar los buzones') }));

  useEffect(() => {
    recargar();
    // The pickers need the user and role lists, which have their own permissions: without them the mailboxes still
    // show (assignments as #id) and there is nobody to pick.
    Promise.allSettled([api.get('/usuarios'), api.get('/roles')]).then(([u, r]) => {
      if (u.status === 'fulfilled') setUsuarios((u.value.data || []).filter((x) => x.activo !== false));
      if (r.status === 'fulfilled') setRoles(r.value.data || []);
    });
  }, []);

  const nombreUsuario = (id) => usuarios.find((u) => u.id === id)?.nombre ?? `#${id}`;
  const nombreRol = (id) => roles.find((r) => r.id === id)?.nombre ?? `#${id}`;
  const direccionDe = (id) => buzones.find((b) => b.id === id)?.direccion ?? '';
  const reemplazar = (data) =>
    setBuzones((lista) =>
      lista.some((b) => b.id === data.id) ? lista.map((b) => (b.id === data.id ? data : b)) : [...lista, data],
    );

  const editar = (buzon) => {
    setAsignando(null);
    setForm({ id: buzon.id, original: buzon, valores: { ...VACIO, ...buzon, password: '' } });
  };

  const guardar = async (e) => {
    e.preventDefault();
    setOcupado(true);
    setMensaje(null);
    try {
      const { valores, id, original } = form;
      let data;
      if (id) {
        const cambios = {};
        [...CAMPOS.map((c) => c.key), 'imap_puerto', 'smtp_puerto'].forEach((k) => {
          if (valores[k] !== original[k]) cambios[k] = valores[k];
        });
        if (valores.password) cambios.password = valores.password;
        ({ data } = await api.put(`/mail/buzones/${id}`, cambios));
      } else {
        ({ data } = await api.post('/mail/buzones', valores));
      }
      reemplazar(data);
      setForm(null);
      setMensaje({ tipo: 'ok', texto: 'Guardado' });
    } catch (err) {
      setMensaje({ tipo: 'error', texto: errorDe(err, 'No se pudo guardar') });
    } finally {
      setOcupado(false);
    }
  };

  const probar = async (buzon) => {
    setOcupado(true);
    setMensaje(null);
    try {
      const { data } = await api.post(`/mail/buzones/${buzon.id}/probar`);
      setBuzones((lista) =>
        lista.map((b) =>
          b.id === buzon.id ? { ...b, carpeta_enviados: data.carpeta_enviados, ultimo_error: data.error } : b,
        ),
      );
      setMensaje(
        data.error
          ? { tipo: 'error', texto: data.error }
          : { tipo: 'ok', texto: `Conexión OK. Enviados: ${data.carpeta_enviados || 'no encontrada'}` },
      );
    } catch (err) {
      setMensaje({ tipo: 'error', texto: errorDe(err, 'No se pudo probar la conexión') });
    } finally {
      setOcupado(false);
    }
  };

  const alternar = (lista, id) => (lista.includes(id) ? lista.filter((x) => x !== id) : [...lista, id]);

  const guardarAsignaciones = async () => {
    setOcupado(true);
    setMensaje(null);
    try {
      const { id, usuario_ids, rol_ids } = asignando;
      const { data } = await api.put(`/mail/buzones/${id}/asignaciones`, { usuario_ids, rol_ids });
      reemplazar(data);
      setAsignando(null);
      setMensaje({ tipo: 'ok', texto: 'Asignaciones guardadas' });
    } catch (err) {
      setMensaje({ tipo: 'error', texto: errorDe(err, 'No se pudieron guardar las asignaciones') });
    } finally {
      setOcupado(false);
    }
  };

  const valor = (k) => form.valores[k];
  // A new mailbox is filled from its domain. `aMano` are the server fields typed by hand: a domain never overwrites
  // them. `usuarioCopiado` says the user holds a copy of the address, so it follows the address while the domain
  // says "address = user" and is cleared when it does not (an unknown domain may log in with another user). A user
  // typed by hand (`usuarioAuto` false) is never touched.
  const cambiar = (k, v) =>
    setForm((f) => {
      const valores = { ...f.valores, [k]: v };
      if (f.id) return { ...f, valores }; // an existing mailbox is edited field by field, never refilled
      if (k === 'usuario') return { ...f, valores, usuarioAuto: false, usuarioCopiado: false };
      if (CAMPOS_SERVIDOR.includes(k)) return { ...f, valores, aMano: [...new Set([...(f.aMano ?? []), k])] };
      if (k !== 'direccion') return { ...f, valores };
      const dominio = buscarDominio(dominios, v);
      const otro = dominio && dominio.id !== f.dominioId;
      const llenos = otro ? llenarDesdeDominio(valores, dominio, f.aMano) : valores;
      const sigue = f.usuarioAuto && Boolean(dominio?.usuario_es_direccion);
      let usuario = llenos.usuario;
      if (sigue) usuario = v;
      else if (f.usuarioCopiado) usuario = '';
      return { ...f, dominioId: dominio?.id ?? '', valores: { ...llenos, usuario }, usuarioCopiado: sigue };
    });

  const elegirDominio = (id) =>
    setForm((f) => {
      const dominio = dominios.find((d) => d.id === Number(id));
      if (!dominio) return { ...f, dominioId: '' };
      const local = f.valores.direccion.split('@')[0];
      const direccion = local ? `${local}@${dominio.dominio}` : f.valores.direccion;
      const valores = { ...llenarDesdeDominio(f.valores, dominio, f.aMano), direccion };
      const sigue = f.usuarioAuto && dominio.usuario_es_direccion && Boolean(local);
      if (sigue) valores.usuario = direccion;
      else if (f.usuarioCopiado) valores.usuario = '';
      return { ...f, dominioId: dominio.id, valores, usuarioCopiado: sigue };
    });

  return (
    <div className={styles.container}>
      <div className={styles.encabezado}>
        <div>
          <h2 className={styles.titulo}>Buzones de mail</h2>
          <p className={styles.secundario}>Las casillas de la empresa y quién ve cada una</p>
        </div>
        <div className={styles.botones}>
          <button
            type="button"
            className={styles.boton}
            onClick={() => {
              setForm(null);
              setAsignando(null);
              setBulk(true);
            }}
          >
            <ListPlus size={14} /> Cargar varios
          </button>
          <button
            type="button"
            className={styles.botonPrimario}
            onClick={() => {
              setBulk(false);
              setAsignando(null);
              setForm({ valores: { ...VACIO }, dominioId: '', usuarioAuto: true, usuarioCopiado: false, aMano: [] });
              api
                .get('/mail/dominios')
                .then(({ data }) => setDominios(Array.isArray(data) ? data : []))
                .catch(() => setDominios([])); // without domains the form is typed by hand, as before
            }}
          >
            <Plus size={14} /> Nuevo buzón
          </button>
        </div>
      </div>

      {bulk && <BulkMailboxLoad onClose={() => setBulk(false)} onCreated={recargar} />}

      {mensaje && (
        <div className={`${styles.mensaje} ${styles[mensaje.tipo]}`} role={mensaje.tipo === 'error' ? 'alert' : 'status'}>
          {mensaje.texto}
        </div>
      )}

      {form && (
        <form className={styles.formulario} onSubmit={guardar} autoComplete="off">
          {!form.id && dominios.length > 0 && (
            <label className={styles.campo}>
              <span>Dominio</span>
              <select
                className={styles.input}
                value={form.dominioId ?? ''}
                onChange={(e) => elegirDominio(e.target.value)}
              >
                <option value="">Otro (lo escribo yo)</option>
                {dominios.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.dominio}
                  </option>
                ))}
              </select>
            </label>
          )}
          {CAMPOS.map(({ key, label, type }) => (
            <label key={key} className={styles.campo}>
              <span>{label}</span>
              <input
                className={styles.input}
                type={type || 'text'}
                {...SIN_AUTOCOMPLETAR}
                required
                value={valor(key)}
                onChange={(e) => cambiar(key, e.target.value)}
              />
            </label>
          ))}
          <label className={styles.campo}>
            <span>Puerto IMAP</span>
            <select
              className={styles.input}
              value={valor('imap_puerto')}
              onChange={(e) => cambiar('imap_puerto', Number(e.target.value))}
            >
              <option value={993}>993 (SSL)</option>
            </select>
          </label>
          <label className={styles.campo}>
            <span>Puerto SMTP</span>
            <select
              className={styles.input}
              value={valor('smtp_puerto')}
              onChange={(e) => cambiar('smtp_puerto', Number(e.target.value))}
            >
              <option value={465}>465 (SSL)</option>
              <option value={587}>587 (STARTTLS)</option>
            </select>
          </label>
          <label className={styles.campo}>
            <span>Contraseña</span>
            <input
              className={`${styles.input} ${styles.secreto}`}
              type="text"
              {...SIN_AUTOCOMPLETAR}
              spellCheck={false}
              autoCapitalize="off"
              required={!form.id}
              placeholder={form.id ? 'Dejala vacía para no cambiarla' : ''}
              value={valor('password')}
              onChange={(e) => cambiar('password', e.target.value)}
            />
          </label>
          {form.id && (
            <p className={styles.ayuda}>Si cambiás servidor, puerto o usuario, volvé a cargar la contraseña.</p>
          )}
          <div className={styles.accionesForm}>
            <button type="submit" className={styles.botonPrimario} disabled={ocupado}>
              <Save size={14} /> Guardar
            </button>
            <button type="button" className={styles.boton} onClick={() => setForm(null)}>
              <X size={14} /> Cancelar
            </button>
          </div>
        </form>
      )}

      <PhoneTable>
        <table className={styles.tabla}>
          <thead>
            <tr>
              <th>Dirección</th>
              <th>Estado</th>
              <th>Lo ven</th>
              <th aria-label="Acciones" />
            </tr>
          </thead>
          <tbody>
            {buzones.map((b) => (
              <tr key={b.id} className={asignando?.id === b.id ? styles.filaActiva : undefined}>
                <td>
                  <div className={styles.direccion}>{b.direccion}</div>
                  <div className={styles.secundario}>{b.nombre}</div>
                </td>
                <td>
                  <div className={styles.estado}>
                    <span
                      className={`${styles.punto} ${b.ultimo_error ? styles.puntoError : b.activo ? styles.puntoOk : ''}`}
                      aria-hidden="true"
                    />
                    {b.activo ? 'Activo' : 'Inactivo'}
                  </div>
                  <div className={styles.secundario}>{b.tiene_password ? 'Contraseña cargada' : 'Sin contraseña'}</div>
                  {b.ultimo_error && <div className={styles.errorTexto}>{b.ultimo_error}</div>}
                </td>
                <td>
                  <div className={styles.personas}>
                    {b.usuario_ids.map((id) => (
                      <span key={`u${id}`} className={styles.persona}>
                        {nombreUsuario(id)}
                      </span>
                    ))}
                    {b.rol_ids.map((id) => (
                      <span key={`r${id}`} className={`${styles.persona} ${styles.rol}`}>
                        Rol {nombreRol(id)}
                      </span>
                    ))}
                    {b.usuario_ids.length + b.rol_ids.length === 0 && <span className={styles.secundario}>Nadie</span>}
                  </div>
                </td>
                {/* The cell stays a table cell; the flex lives on the inner div (a flex td broke the row borders). */}
                <td className={styles.acciones}>
                  <div className={styles.botones}>
                    <button
                      type="button"
                      className={styles.botonIcono}
                      aria-label={`Editar ${b.direccion}`}
                      title="Editar"
                      onClick={() => editar(b)}
                    >
                      <Pencil size={14} />
                    </button>
                    <button
                      type="button"
                      className={styles.botonIcono}
                      aria-label={`Probar ${b.direccion}`}
                      title="Probar la conexión"
                      disabled={ocupado}
                      onClick={() => probar(b)}
                    >
                      <Plug size={14} />
                    </button>
                    <button
                      type="button"
                      className={styles.botonIcono}
                      aria-label={`Asignar ${b.direccion}`}
                      title="Quién lo ve"
                      onClick={() => {
                        setForm(null);
                        setAsignando({ id: b.id, usuario_ids: [...b.usuario_ids], rol_ids: [...b.rol_ids] });
                      }}
                    >
                      <Users size={14} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
            {buzones.length === 0 && (
              <tr>
                <td colSpan={4} className={styles.secundario}>
                  Todavía no hay buzones cargados
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </PhoneTable>

      {asignando && (
        <aside className={styles.panel} aria-label={`Quién ve ${direccionDe(asignando.id)}`}>
          <header className={styles.panelCabecera}>
            <div>
              <h3 className={styles.panelTitulo}>Quién ve {direccionDe(asignando.id)}</h3>
              <p className={styles.secundario}>Por usuario o por rol</p>
            </div>
            <button type="button" className={styles.botonIconoFantasma} aria-label="Cerrar" onClick={() => setAsignando(null)}>
              <X size={16} />
            </button>
          </header>
          <div className={styles.panelCuerpo}>
            <p className={styles.grupo}>Usuarios</p>
            {usuarios.map((u) => (
              <label key={`u${u.id}`} className={styles.check}>
                <input
                  type="checkbox"
                  aria-label={u.nombre}
                  checked={asignando.usuario_ids.includes(u.id)}
                  onChange={() => setAsignando({ ...asignando, usuario_ids: alternar(asignando.usuario_ids, u.id) })}
                />
                {u.nombre}
              </label>
            ))}
            <p className={styles.grupo}>Roles</p>
            {roles.map((r) => (
              <label key={`r${r.id}`} className={styles.check}>
                <input
                  type="checkbox"
                  aria-label={`Rol ${r.nombre}`}
                  checked={asignando.rol_ids.includes(r.id)}
                  onChange={() => setAsignando({ ...asignando, rol_ids: alternar(asignando.rol_ids, r.id) })}
                />
                {r.nombre}
              </label>
            ))}
          </div>
          <footer className={styles.panelPie}>
            <button type="button" className={styles.botonPrimario} disabled={ocupado} onClick={guardarAsignaciones}>
              <Save size={14} /> Guardar asignaciones
            </button>
            <button type="button" className={styles.botonFantasma} onClick={() => setAsignando(null)}>
              Cancelar
            </button>
          </footer>
        </aside>
      )}
    </div>
  );
}
