import { useEffect, useState } from 'react';
import { KeyRound, Pencil, Plug, Plus, Save, X } from 'lucide-react';
import api from '../services/api';
import PhoneTable from './kit/PhoneTable';
import styles from './PanelGbpWsVendedores.module.css';
import { errorApi } from './mail/errorApi';

const VACIO = { canal: '', sm_id: '', usuario: '', password: '', activo: true };

// Sales channels with their own GBP user (tn-pedidos-gbp): Pricing creates that channel's orders in GBP with it.
const CANALES = { tiendanube: 'Canal Tienda Nube' };

// Keep the browser's and the extensions' password managers out: this form stores a seller's GBP web-service login,
// not the user's own sign-in. Chromium ignores autocomplete=off on a password input, so the password is a text input
// masked by CSS (`.secreto`), as in Admin → Mail.
const SIN_AUTOCOMPLETAR = { autoComplete: 'off', 'data-1p-ignore': '', 'data-lpignore': 'true', 'data-bwignore': '' };

const fecha = (valor) =>
  valor ? new Date(valor).toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short' }) : null;

// Admin → Usuarios GBP (only gbp.ws_vendedores): the GBP web-service user of each seller. GBP gives a new customer the
// seller of the web-service user that creates it, so the customer create logs in with the chosen seller's user. The
// password is write-only: typed on create, then shown only as "cargada" until "Cambiar" asks for a new one.
export default function PanelGbpWsVendedores() {
  const [filas, setFilas] = useState([]);
  const [vendedores, setVendedores] = useState([]);
  const [form, setForm] = useState(null); // { id?: number, original?, valores, cambiarPassword }
  const [mensaje, setMensaje] = useState(null);
  const [ocupado, setOcupado] = useState(false);

  useEffect(() => {
    api
      .get('/gbp/ws-vendedores')
      .then(({ data }) => setFilas(data || []))
      .catch((err) => setMensaje({ tipo: 'error', texto: errorApi(err, 'No se pudieron cargar los usuarios de GBP') }));
    api
      .get('/clientes/filtros/vendedores')
      .then(({ data }) => {
        const unicos = new Map();
        (data || []).forEach((v) => unicos.has(v.sm_id) || unicos.set(v.sm_id, v));
        setVendedores([...unicos.values()]);
      })
      .catch(() => setVendedores([]));
  }, []);

  const reemplazar = (data) =>
    setFilas((lista) =>
      lista.some((f) => f.id === data.id) ? lista.map((f) => (f.id === data.id ? data : f)) : [...lista, data],
    );

  const esCanal = Boolean(form?.valores.canal);
  // A seller already loaded is not offered again (one WS user per seller), except the one being edited. A channel's
  // user may go with any seller: it does not count as that seller's user.
  const disponibles = esCanal
    ? vendedores
    : vendedores.filter(
        (v) => v.sm_id === form?.original?.sm_id || !filas.some((f) => !f.canal && f.sm_id === v.sm_id),
      );
  // One user per channel.
  const canalesLibres = Object.keys(CANALES).filter((c) => c === form?.original?.canal || !filas.some((f) => f.canal === c));

  const nuevo = () => setForm({ valores: { ...VACIO }, cambiarPassword: true });
  const editar = (fila) =>
    setForm({
      id: fila.id,
      original: fila,
      valores: { canal: fila.canal || '', sm_id: fila.sm_id, usuario: fila.usuario, password: '', activo: fila.activo },
      cambiarPassword: false,
    });

  const valor = (k) => form.valores[k];
  const cambiar = (k, v) => setForm({ ...form, valores: { ...form.valores, [k]: v } });
  // GBP checks the password against the user: a new user always needs its password again.
  const pidePassword = form && (form.cambiarPassword || (form.id && valor('usuario') !== form.original.usuario));

  const guardar = async (e) => {
    e.preventDefault();
    setOcupado(true);
    setMensaje(null);
    try {
      const { valores, id, original } = form;
      let data;
      if (id) {
        const cambios = {};
        ['sm_id', 'usuario', 'activo'].forEach((k) => {
          if (valores[k] !== original[k]) cambios[k] = valores[k];
        });
        if (pidePassword) cambios.password = valores.password;
        ({ data } = await api.put(`/gbp/ws-vendedores/${id}`, cambios));
      } else {
        ({ data } = await api.post('/gbp/ws-vendedores', {
          sm_id: valores.sm_id,
          usuario: valores.usuario,
          password: valores.password,
          ...(valores.canal ? { canal: valores.canal } : {}),
        }));
      }
      reemplazar(data);
      setForm(null);
      setMensaje({ tipo: 'ok', texto: 'Guardado' });
    } catch (err) {
      setMensaje({ tipo: 'error', texto: errorApi(err, 'No se pudo guardar') });
    } finally {
      setOcupado(false);
    }
  };

  const probar = async (fila) => {
    setOcupado(true);
    setMensaje(null);
    try {
      const { data } = await api.post(`/gbp/ws-vendedores/${fila.id}/probar`);
      setFilas((lista) =>
        lista.map((f) => (f.id === fila.id ? { ...f, ultimo_error: data.error, probado_el: new Date().toISOString() } : f)),
      );
      setMensaje(
        data.ok
          ? { tipo: 'ok', texto: `Conexión OK con el usuario de ${fila.sm_nombre || `vendedor ${fila.sm_id}`}` }
          : { tipo: 'error', texto: data.error },
      );
    } catch (err) {
      setMensaje({ tipo: 'error', texto: errorApi(err, 'No se pudo probar la conexión') });
    } finally {
      setOcupado(false);
    }
  };

  return (
    <div className={styles.container}>
      <div className={styles.encabezado}>
        <div>
          <h2 className={styles.titulo}>Usuarios de GBP por vendedor</h2>
          <p className={styles.secundario}>
            GBP le pone a cada cliente nuevo el vendedor del usuario que lo crea: el alta de clientes entra con el usuario
            del vendedor elegido. El usuario del canal Tienda Nube es el que usa Pricing para crear los pedidos de Tienda
            Nube en GBP.
          </p>
        </div>
        <button type="button" className={styles.botonPrimario} onClick={nuevo}>
          <Plus size={14} /> Nuevo usuario
        </button>
      </div>

      {mensaje && (
        <div className={`${styles.mensaje} ${styles[mensaje.tipo]}`} role={mensaje.tipo === 'error' ? 'alert' : 'status'}>
          {mensaje.texto}
        </div>
      )}

      {form && (
        <form className={styles.formulario} onSubmit={guardar} autoComplete="off">
          {!form.id && canalesLibres.length > 0 && (
            <label className={styles.campo}>
              <span>Para</span>
              <select
                className={styles.input}
                value={valor('canal')}
                onChange={(e) => setForm({ ...form, valores: { ...form.valores, canal: e.target.value, sm_id: '' } })}
              >
                <option value="">Un vendedor</option>
                {canalesLibres.map((c) => (
                  <option key={c} value={c}>
                    {CANALES[c]}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className={styles.campo}>
            <span>{esCanal ? 'Vendedor de los pedidos' : 'Vendedor'}</span>
            <select
              className={styles.input}
              required
              value={valor('sm_id')}
              onChange={(e) => cambiar('sm_id', e.target.value === '' ? '' : Number(e.target.value))}
            >
              <option value="">Elegí un vendedor</option>
              {disponibles.map((v) => (
                <option key={v.sm_id} value={v.sm_id}>
                  {v.sm_name}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.campo}>
            <span>Usuario de GBP</span>
            <input
              className={styles.input}
              type="text"
              {...SIN_AUTOCOMPLETAR}
              required
              maxLength={100}
              value={valor('usuario')}
              onChange={(e) => cambiar('usuario', e.target.value)}
            />
          </label>
          {pidePassword ? (
            <label className={styles.campo}>
              <span>Contraseña de GBP</span>
              <input
                className={`${styles.input} ${styles.secreto}`}
                type="text"
                {...SIN_AUTOCOMPLETAR}
                spellCheck={false}
                autoCapitalize="off"
                required
                value={valor('password')}
                onChange={(e) => cambiar('password', e.target.value)}
              />
            </label>
          ) : (
            <div className={styles.campo}>
              <span>Contraseña de GBP</span>
              <div className={styles.passwordCargada}>
                <span>Cargada</span>
                <button
                  type="button"
                  className={styles.boton}
                  onClick={() => setForm({ ...form, cambiarPassword: true })}
                >
                  <KeyRound size={14} /> Cambiar
                </button>
              </div>
            </div>
          )}
          {form.id && (
            <label className={styles.checkCampo}>
              <input type="checkbox" checked={valor('activo')} onChange={(e) => cambiar('activo', e.target.checked)} />
              Activo (se puede crear clientes con este vendedor)
            </label>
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
              <th>Vendedor</th>
              <th>Usuario de GBP</th>
              <th>Estado</th>
              <th aria-label="Acciones" />
            </tr>
          </thead>
          <tbody>
            {filas.map((f) => {
              const vendedor = f.sm_nombre || `Vendedor ${f.sm_id}`;
              const nombre = f.canal ? CANALES[f.canal] || f.canal : vendedor;
              return (
                <tr key={f.id}>
                  <td>
                    <div className={styles.direccion}>{nombre}</div>
                    <div className={styles.secundario}>{f.canal ? `Pedidos con ${vendedor} (#${f.sm_id})` : `#${f.sm_id}`}</div>
                  </td>
                  <td>
                    <div>{f.usuario}</div>
                    <div className={styles.secundario}>{f.tiene_password ? 'Contraseña cargada' : 'Sin contraseña'}</div>
                  </td>
                  <td>
                    <div className={styles.estado}>
                      <span
                        className={`${styles.punto} ${f.ultimo_error ? styles.puntoError : f.activo ? styles.puntoOk : ''}`}
                        aria-hidden="true"
                      />
                      {f.activo ? 'Activo' : 'Inactivo'}
                    </div>
                    {f.probado_el && <div className={styles.secundario}>Probado {fecha(f.probado_el)}</div>}
                    {f.ultimo_error && <div className={styles.errorTexto}>{f.ultimo_error}</div>}
                  </td>
                  {/* The cell stays a table cell; the flex lives on the inner div (a flex td breaks the row borders). */}
                  <td className={styles.acciones}>
                    <div className={styles.botones}>
                      <button
                        type="button"
                        className={styles.botonIcono}
                        aria-label={`Editar ${nombre}`}
                        title="Editar"
                        onClick={() => editar(f)}
                      >
                        <Pencil size={14} />
                      </button>
                      <button
                        type="button"
                        className={styles.botonIcono}
                        aria-label={`Probar conexión de ${nombre}`}
                        title="Probar conexión"
                        disabled={ocupado}
                        onClick={() => probar(f)}
                      >
                        <Plug size={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              );
            })}
            {filas.length === 0 && (
              <tr>
                <td colSpan={4} className={styles.secundario}>
                  Todavía no hay usuarios de GBP cargados: sin uno, no se pueden crear clientes con ese vendedor
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </PhoneTable>
    </div>
  );
}
