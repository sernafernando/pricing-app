import { useEffect, useId, useRef, useState } from 'react';
import { CalendarPlus, X } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import { useAuthStore } from '../../store/authStore';
import { motivo } from '../odooCalendario/errores';
import styles from './CrearEnOdoo.module.css';

/**
 * "Crear en Odoo" from any Pricing context: a task (POST /odoo/tareas, study §8.4) or an event
 * (POST /odoo/calendario/eventos, §8.3), pre-filled from where it is opened. "Que todo tenga que ver con todo":
 * `ruta` is the Pricing path back to the context (e.g. `/whatsapp?chat=77`), sent as the record's `ref` and written in
 * the description as a full link; `custId` ties it to the GBP customer, so the customer's tasks and events find it.
 * Every call runs in Odoo with the person's own key; Odoo's message is shown as is. Needs `odoo.calendario_tareas`;
 * without `clientes.ver` the record is not tied to the customer (no `cust_id` nor `ref`).
 */
const local = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}T${String(
    d.getHours(),
  ).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;

function proximaHora() {
  const inicio = new Date();
  inicio.setMinutes(0, 0, 0);
  inicio.setHours(inicio.getHours() + 1);
  const fin = new Date(inicio);
  fin.setHours(fin.getHours() + 1);
  return { inicio: local(inicio), fin: local(fin) };
}

function Formulario({ nombre, ruta, custId, atado, detalle, onClose }) {
  const ids = useId();
  const usuarioId = useAuthStore((state) => state.user?.id);
  const enlace = ruta ? `${window.location.origin}${ruta}` : null;
  const [tipo, setTipo] = useState('tarea');
  const [form, setForm] = useState(() => ({
    nombre: nombre ?? '',
    descripcion: [detalle, enlace && `Abrir en Pricing: ${enlace}`].filter(Boolean).join('\n'),
    proyecto: '',
    vence: '',
    invitadosEditan: false,
    ...proximaHora(),
  }));
  const [proyectos, setProyectos] = useState(null);
  const [error, setError] = useState(null);
  const [enviando, setEnviando] = useState(false);
  const [hecho, setHecho] = useState(null);
  const dialogo = useRef(null);

  // The dialog takes the focus, so Escape closes only it and never the sheet or page that opened it.
  useEffect(() => {
    dialogo.current?.focus();
  }, []);

  useEffect(() => {
    let vigente = true;
    api
      .get('/odoo/tareas/proyectos')
      .then(({ data }) => vigente && setProyectos(data))
      .catch((err) => vigente && setError(motivo(err, 'No se pudieron leer los proyectos de Odoo')));
    return () => {
      vigente = false;
    };
  }, []);

  const cambiar = (campo) => (e) => setForm((previo) => ({ ...previo, [campo]: e.target.value }));

  const crear = async () => {
    setError(null);
    const nombreLimpio = form.nombre.trim();
    if (!nombreLimpio) return setError('Poné un título');
    const extra = {};
    if (form.descripcion.trim()) extra.descripcion = form.descripcion.trim();
    if (custId) extra.cust_id = custId;
    if (ruta && atado) extra.ref = ruta;
    let url;
    let body;
    if (tipo === 'tarea') {
      if (!form.proyecto) return setError('Elegí el proyecto');
      url = '/odoo/tareas';
      body = { proyecto_id: Number(form.proyecto), nombre: nombreLimpio, asignados: usuarioId ? [usuarioId] : [] };
      if (form.vence) body.vence = new Date(form.vence).toISOString();
    } else {
      if (!form.inicio || !form.fin || form.fin <= form.inicio) return setError('El fin tiene que ser después del inicio');
      url = '/odoo/calendario/eventos';
      body = {
        nombre: nombreLimpio,
        inicio: new Date(form.inicio).toISOString(),
        fin: new Date(form.fin).toISOString(),
        todo_el_dia: false,
        invitados: [],
        invitados_editan: form.invitadosEditan,
      };
    }
    setEnviando(true);
    try {
      await api.post(url, { ...body, ...extra });
      setHecho(tipo === 'tarea' ? 'Tarea creada en Odoo' : 'Evento creado en Odoo');
    } catch (err) {
      setError(motivo(err, 'Odoo no pudo crearlo'));
    } finally {
      setEnviando(false);
    }
    return undefined;
  };

  return (
    <div className="modal-overlay-tesla">
      <div
        className="modal-tesla"
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${ids}-t`}
        tabIndex={-1}
        ref={dialogo}
        onKeyDown={(e) => {
          if (e.key !== 'Escape') return;
          e.stopPropagation();
          onClose();
        }}
      >
        <div className="modal-header-tesla">
          <h2 id={`${ids}-t`} className="modal-title-tesla">Crear en Odoo</h2>
          <button type="button" className="btn-close-tesla" onClick={onClose} aria-label="Cerrar">
            <X size={14} />
          </button>
        </div>
        <div className="modal-body-tesla">
          {hecho ? (
            <p className={styles.hecho} role="status">{hecho}</p>
          ) : (
            <div className={styles.form}>
              <div className={styles.tipos} role="radiogroup" aria-label="Qué crear">
                {[['tarea', 'Tarea'], ['evento', 'Evento']].map(([valor, texto]) => (
                  <label key={valor} className={styles.tipo}>
                    <input type="radio" name={`${ids}-tipo`} checked={tipo === valor} onChange={() => {
                        setTipo(valor);
                        setError(null);
                      }} />
                    {texto}
                  </label>
                ))}
              </div>
              <label className={styles.field}>
                <span>Título</span>
                <input className={styles.input} value={form.nombre} maxLength={500} onChange={cambiar('nombre')} />
              </label>
              {tipo === 'tarea' ? (
                <div className={styles.fila}>
                  <label className={styles.field}>
                    <span>Proyecto</span>
                    <select className={styles.input} value={form.proyecto} onChange={cambiar('proyecto')} disabled={!proyectos}>
                      <option value="">{proyectos ? 'Elegir…' : 'Cargando…'}</option>
                      {(proyectos ?? []).map((p) => (
                        <option key={p.id} value={p.id}>{p.nombre}</option>
                      ))}
                    </select>
                  </label>
                  <label className={styles.field}>
                    <span>Vence</span>
                    <input type="datetime-local" className={styles.input} value={form.vence} onChange={cambiar('vence')} />
                  </label>
                </div>
              ) : (
                <>
                  <div className={styles.fila}>
                    <label className={styles.field}>
                      <span>Inicio</span>
                      <input type="datetime-local" className={styles.input} value={form.inicio} onChange={cambiar('inicio')} />
                    </label>
                    <label className={styles.field}>
                      <span>Fin</span>
                      <input type="datetime-local" className={styles.input} value={form.fin} onChange={cambiar('fin')} />
                    </label>
                  </div>
                  <label className={styles.tipo}>
                    <input
                      type="checkbox"
                      role="switch"
                      checked={form.invitadosEditan}
                      onChange={(e) => setForm((previo) => ({ ...previo, invitadosEditan: e.target.checked }))}
                    />
                    Los invitados pueden editar
                  </label>
                </>
              )}
              <label className={styles.field}>
                <span>Descripción</span>
                <textarea className={styles.input} rows={3} value={form.descripcion} onChange={cambiar('descripcion')} />
              </label>
              {error && <div className={styles.error} role="alert">{error}</div>}
            </div>
          )}
        </div>
        <div className="modal-footer-tesla">
          <button type="button" className="btn-tesla outline sm" onClick={onClose}>
            {hecho ? 'Cerrar' : 'Cancelar'}
          </button>
          {!hecho && (
            <button type="button" className="btn-tesla primary sm" disabled={enviando} onClick={crear}>
              {enviando ? 'Creando…' : tipo === 'tarea' ? 'Crear tarea' : 'Crear evento'}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default function CrearEnOdoo({ nombre, ruta, custId, detalle }) {
  const { tienePermiso } = usePermisos();
  const [abierto, setAbierto] = useState(false);
  if (!tienePermiso('odoo.calendario_tareas')) return null;
  const atado = tienePermiso('clientes.ver');
  return (
    <>
      <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => setAbierto(true)}>
        <CalendarPlus size={14} aria-hidden="true" /> Crear en Odoo
      </button>
      {abierto && (
        <Formulario
          nombre={nombre}
          ruta={ruta}
          custId={atado ? custId : undefined}
          atado={atado}
          detalle={detalle}
          onClose={() => setAbierto(false)}
        />
      )}
    </>
  );
}
