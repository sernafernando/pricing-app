import { useEffect, useState } from 'react';
import { Pencil, Plus, Save, Trash2, X } from 'lucide-react';
import api from '../services/api';
import { errorApi } from './mail/errorApi';
import { puertoConSeguridad } from './mail/dominios';
import PhoneTable from './kit/PhoneTable';
import styles from './PanelMailBuzones.module.css';
import propios from './PanelMailDominios.module.css';

const VACIO = {
  dominio: '',
  imap_host: '',
  imap_puerto: 993,
  smtp_host: '',
  smtp_puerto: 465,
  usuario_es_direccion: false,
};
const CAMPOS = ['dominio', 'imap_host', 'imap_puerto', 'smtp_host', 'smtp_puerto', 'usuario_es_direccion'];

const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;

// Editing a domain fills only the mailboxes created after it (owner, 17/12): say so where it is edited.
const alEditar = (buzones) => {
  if (buzones === 0) return 'Completa los buzones nuevos de este dominio';
  if (buzones === 1) return 'Completa los buzones nuevos. El buzón ya cargado no cambia';
  return `Completa los buzones nuevos. Los ${buzones} buzones ya cargados no cambian`;
};

// Admin → Mail → Dominios (mail.administrar, handoffs/mail-dominios-servidor-tarea.md): each domain's IMAP and SMTP
// servers, loaded once, so a new mailbox of the domain is filled from them. A domain is a template: editing or
// deleting it never changes the mailboxes already loaded. Direction A: a title with a count line, and create and
// edit in the side panel, like "Quién ve" in the mailboxes below.
export default function PanelMailDominios() {
  const [dominios, setDominios] = useState([]);
  const [error, setError] = useState(null);
  const [editando, setEditando] = useState(null); // { id?, original?, valores, error?, borrando? }
  const [ocupado, setOcupado] = useState(false);

  useEffect(() => {
    api
      .get('/mail/dominios')
      .then(({ data }) => setDominios(Array.isArray(data) ? data : []))
      .catch((err) => setError(errorApi(err, 'No se pudieron cargar los dominios')));
  }, []);

  const cambiar = (k, v) => setEditando((e) => ({ ...e, valores: { ...e.valores, [k]: v }, error: null }));
  const valor = (k) => editando.valores[k];

  const guardar = async (ev) => {
    ev.preventDefault();
    setOcupado(true);
    try {
      const cuerpo = Object.fromEntries(CAMPOS.map((k) => [k, editando.valores[k]]));
      const { data } = editando.id
        ? await api.put(`/mail/dominios/${editando.id}`, cuerpo)
        : await api.post('/mail/dominios', cuerpo);
      setDominios((lista) =>
        (lista.some((d) => d.id === data.id) ? lista.map((d) => (d.id === data.id ? data : d)) : [...lista, data]).sort(
          (a, b) => a.dominio.localeCompare(b.dominio),
        ),
      );
      setEditando(null);
    } catch (err) {
      setEditando((e) => ({ ...e, error: errorApi(err, 'No se pudo guardar el dominio') }));
    } finally {
      setOcupado(false);
    }
  };

  const borrar = async () => {
    setOcupado(true);
    try {
      await api.delete(`/mail/dominios/${editando.id}`);
      setDominios((lista) => lista.filter((d) => d.id !== editando.id));
      setEditando(null);
    } catch (err) {
      setEditando((e) => ({ ...e, borrando: false, error: errorApi(err, 'No se pudo borrar el dominio') }));
    } finally {
      setOcupado(false);
    }
  };

  const titulo = editando?.id ? `Dominio ${editando.original.dominio}` : 'Nuevo dominio';
  const buzones = dominios.reduce((n, d) => n + d.buzones, 0);

  return (
    <div className={propios.container}>
      <div className={styles.encabezado}>
        <div>
          <h2 className={styles.titulo}>Dominios</h2>
          <p className={styles.secundario}>
            {plural(dominios.length, 'dominio', 'dominios')} · {plural(buzones, 'buzón', 'buzones')}
          </p>
        </div>
        <button
          type="button"
          className={styles.botonPrimario}
          onClick={() => setEditando({ valores: { ...VACIO } })}
        >
          <Plus size={14} /> Nuevo dominio
        </button>
      </div>

      {error && (
        <div className={`${styles.mensaje} ${styles.error}`} role="alert">
          {error}
        </div>
      )}

      <PhoneTable>
        <table className={styles.tabla} aria-label="Dominios de mail">
          <thead>
            <tr>
              <th>Dominio</th>
              <th>IMAP</th>
              <th>SMTP</th>
              <th>Usuario</th>
              <th aria-label="Acciones" />
            </tr>
          </thead>
          <tbody>
            {dominios.map((d) => (
              <tr key={d.id} className={editando?.id === d.id ? styles.filaActiva : undefined}>
                <td>
                  <div className={styles.direccion}>{d.dominio}</div>
                  <div className={styles.secundario}>{plural(d.buzones, 'buzón', 'buzones')}</div>
                </td>
                <td>
                  <div>{d.imap_host}</div>
                  <div className={styles.secundario}>{puertoConSeguridad(d.imap_puerto)}</div>
                </td>
                <td>
                  <div>{d.smtp_host}</div>
                  <div className={styles.secundario}>{puertoConSeguridad(d.smtp_puerto)}</div>
                </td>
                <td className={styles.personas}>
                  {d.usuario_es_direccion ? 'Igual a la dirección' : 'Se escribe aparte'}
                </td>
                <td className={styles.acciones}>
                  <div className={styles.botones}>
                    <button
                      type="button"
                      className={styles.botonIcono}
                      aria-label={`Editar ${d.dominio}`}
                      title="Editar"
                      onClick={() => setEditando({ id: d.id, original: d, valores: { ...VACIO, ...d } })}
                    >
                      <Pencil size={14} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
            {dominios.length === 0 && (
              <tr>
                <td colSpan={5} className={styles.secundario}>
                  Todavía no hay dominios: cargá uno y los buzones nuevos de ese dominio se completan solos
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </PhoneTable>

      {editando && (
        <aside className={styles.panel} aria-label={titulo}>
          <header className={styles.panelCabecera}>
            <div>
              <h3 className={styles.panelTitulo}>{titulo}</h3>
              <p className={styles.secundario}>
                {editando.id ? alEditar(editando.original.buzones) : 'Los buzones nuevos de este dominio se completan con estos datos'}
              </p>
            </div>
            <button type="button" className={styles.botonIconoFantasma} aria-label="Cerrar" onClick={() => setEditando(null)}>
              <X size={16} />
            </button>
          </header>
          <form className={styles.panelCuerpo} onSubmit={guardar} autoComplete="off" id="form-dominio">
            <label className={propios.campo}>
              <span>Dominio</span>
              <input
                className={styles.input}
                required
                placeholder="empresa.com.ar"
                value={valor('dominio')}
                onChange={(e) => cambiar('dominio', e.target.value)}
              />
            </label>
            <p className={styles.grupo}>Entrada (IMAP)</p>
            <label className={propios.campo}>
              <span>Servidor IMAP</span>
              <input
                className={styles.input}
                required
                value={valor('imap_host')}
                onChange={(e) => cambiar('imap_host', e.target.value)}
              />
            </label>
            <label className={propios.campo}>
              <span>Seguridad IMAP</span>
              <select
                className={styles.input}
                value={valor('imap_puerto')}
                onChange={(e) => cambiar('imap_puerto', Number(e.target.value))}
              >
                <option value={993}>SSL/TLS · puerto 993</option>
              </select>
            </label>
            <p className={styles.grupo}>Salida (SMTP)</p>
            <label className={propios.campo}>
              <span>Servidor SMTP</span>
              <input
                className={styles.input}
                required
                value={valor('smtp_host')}
                onChange={(e) => cambiar('smtp_host', e.target.value)}
              />
            </label>
            <label className={propios.campo}>
              <span>Seguridad SMTP</span>
              <select
                className={styles.input}
                value={valor('smtp_puerto')}
                onChange={(e) => cambiar('smtp_puerto', Number(e.target.value))}
              >
                <option value={465}>SSL/TLS · puerto 465</option>
                <option value={587}>STARTTLS · puerto 587</option>
              </select>
            </label>
            <label className={styles.check}>
              <input
                type="checkbox"
                checked={valor('usuario_es_direccion')}
                onChange={(e) => cambiar('usuario_es_direccion', e.target.checked)}
              />
              La dirección y el usuario son iguales
            </label>
            {editando.error && (
              <div className={`${styles.mensaje} ${styles.error}`} role="alert">
                {editando.error}
              </div>
            )}
            {editando.id && (
              <div className={propios.zonaBorrar}>
                {editando.borrando ? (
                  <>
                    <p className={styles.secundario}>Los buzones del dominio siguen como están</p>
                    <button type="button" className={propios.borrar} disabled={ocupado} onClick={borrar}>
                      <Trash2 size={14} /> Sí, borrar
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    className={propios.borrar}
                    onClick={() => setEditando((e) => ({ ...e, borrando: true }))}
                  >
                    <Trash2 size={14} /> Borrar dominio
                  </button>
                )}
              </div>
            )}
          </form>
          <footer className={styles.panelPie}>
            <button type="submit" form="form-dominio" className={styles.botonPrimario} disabled={ocupado}>
              <Save size={14} /> Guardar dominio
            </button>
            <button type="button" className={styles.botonFantasma} onClick={() => setEditando(null)}>
              Cancelar
            </button>
          </footer>
        </aside>
      )}
    </div>
  );
}
