import { useEffect, useState } from 'react';
import api from '../services/api';
import { motivo } from '../components/crmOportunidades/formato';
import PhoneTable from '../components/kit/PhoneTable';
import styles from '../components/crmOportunidades/Oportunidades.module.css';
import phone from '../styles/phone.module.css';

const RESULTADOS = [
  { valor: 'abierta', texto: 'Abierta' },
  { valor: 'ganada', texto: 'Ganada' },
  { valor: 'perdida', texto: 'Perdida' },
];
const NUEVA = { nombre: '', orden: '', probabilidad: '', resultado: 'abierta' };
const ordenar = (lista) => [...lista].sort((a, b) => a.orden - b.orden || a.id - b.id);
const comoForm = (e) => ({ nombre: e.nombre, orden: String(e.orden), probabilidad: String(e.probabilidad), resultado: e.resultado });
const entero = (v, min, max) => {
  const n = Number(v);
  return v.trim() !== '' && Number.isInteger(n) && n >= min && n <= max;
};

function Fila({ etapa, ocupado, onGuardar }) {
  const [form, setForm] = useState(() => comoForm(etapa));
  const [base, setBase] = useState(etapa);
  if (base !== etapa) {
    // Saved: the row shows what the server answered.
    setBase(etapa);
    setForm(comoForm(etapa));
  }
  const inicial = comoForm(etapa);
  const cambios = {};
  if (form.nombre.trim() !== inicial.nombre) cambios.nombre = form.nombre.trim();
  if (form.orden !== inicial.orden) cambios.orden = Number(form.orden);
  if (form.probabilidad !== inicial.probabilidad) cambios.probabilidad = Number(form.probabilidad);
  if (form.resultado !== inicial.resultado) cambios.resultado = form.resultado;
  const valida = form.nombre.trim() !== '' && entero(form.orden, 0, 10000) && entero(form.probabilidad, 0, 100);
  const cambiar = (campo) => (ev) => setForm({ ...form, [campo]: ev.target.value });
  const n = etapa.nombre;

  return (
    <tr className={etapa.activa ? undefined : styles.inactiva}>
      <td>
        <input className={styles.entrada} aria-label={`Nombre de ${n}`} maxLength={40} value={form.nombre} onChange={cambiar('nombre')} />
      </td>
      <td>
        <input className={styles.entrada} type="number" min={0} max={10000} aria-label={`Orden de ${n}`} value={form.orden} onChange={cambiar('orden')} />
      </td>
      <td>
        <input className={styles.entrada} type="number" min={0} max={100} aria-label={`Probabilidad de ${n}`} value={form.probabilidad} onChange={cambiar('probabilidad')} />
      </td>
      <td>
        <select className={styles.select} aria-label={`Resultado de ${n}`} value={form.resultado} onChange={cambiar('resultado')}>
          {RESULTADOS.map((r) => (
            <option key={r.valor} value={r.valor}>
              {r.texto}
            </option>
          ))}
        </select>
      </td>
      <td>{etapa.activa ? 'Activa' : 'Inactiva'}</td>
      <td className={styles.accionesFila}>
        <button
          type="button"
          className="btn-tesla outline-subtle-primary sm"
          aria-label={`Guardar ${n}`}
          disabled={ocupado || !valida || Object.keys(cambios).length === 0}
          onClick={() => onGuardar(etapa, cambios)}
        >
          Guardar
        </button>
        <button type="button" className="btn-tesla ghost sm" aria-label={`${etapa.activa ? 'Desactivar' : 'Reactivar'} ${n}`} disabled={ocupado} onClick={() => onGuardar(etapa, { activa: !etapa.activa })}>
          {etapa.activa ? 'Desactivar' : 'Reactivar'}
        </button>
      </td>
    </tr>
  );
}

/**
 * CRM → Etapas del pipeline (`crm.configurar_etapas`): the stages of Oportunidades in funnel order, each with its
 * default probability and result (abierta / ganada / perdida). There is no delete: a stage is deactivated, so the
 * opportunities and history in it keep pointing at it; an inactive one is not offered for new moves.
 */
export default function CrmEtapas() {
  const [etapas, setEtapas] = useState(null);
  const [nueva, setNueva] = useState(NUEVA);
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState(null);
  const [aviso, setAviso] = useState(null);

  useEffect(() => {
    api
      .get('/crm/etapas')
      .then(({ data }) => setEtapas(ordenar(data.etapas)))
      .catch((e) => setError(motivo(e, 'No se pudieron leer las etapas.')));
  }, []);

  const pedir = async (pedido, mensaje) => {
    setOcupado(true);
    setError(null);
    setAviso(null);
    try {
      const { data } = await pedido();
      setEtapas((actuales) => ordenar([...actuales.filter((e) => e.id !== data.id), data]));
      setAviso(mensaje(data));
      return true;
    } catch (e) {
      setError(motivo(e, 'No se pudo guardar la etapa.'));
      return false;
    } finally {
      setOcupado(false);
    }
  };
  const guardar = (etapa, cambios) =>
    pedir(
      () => api.put(`/crm/etapas/${etapa.id}`, cambios),
      (e) => {
        if ('activa' in cambios) return e.activa ? `${e.nombre} reactivada` : `${e.nombre} desactivada: ya no se ofrece para mover oportunidades`;
        return 'probabilidad' in cambios
          ? `${e.nombre} guardada. La nueva probabilidad vale para las oportunidades que entren desde ahora.`
          : `${e.nombre} guardada`;
      },
    );
  const agregar = async () => {
    const cuerpo = {
      nombre: nueva.nombre.trim(),
      orden: nueva.orden.trim() === '' ? 0 : Number(nueva.orden),
      probabilidad: Number(nueva.probabilidad),
      resultado: nueva.resultado,
      activa: true,
    };
    if (await pedir(() => api.post('/crm/etapas', cuerpo), (e) => `Etapa ${e.nombre} agregada`)) setNueva(NUEVA);
  };
  const nuevaValida = nueva.nombre.trim() !== '' && (nueva.orden.trim() === '' || entero(nueva.orden, 0, 10000)) && entero(nueva.probabilidad, 0, 100);
  const cambiarNueva = (campo) => (ev) => setNueva({ ...nueva, [campo]: ev.target.value });

  return (
    <div className={`${styles.pagina} ${phone.screen}`}>
      <header>
        <h1 className={styles.tituloPagina}>Etapas del pipeline</h1>
        <p className={styles.nota}>
          Las columnas de Oportunidades, en este orden. Cada etapa trae una probabilidad que toma la oportunidad al entrar; cambiarla no toca las que ya
          están. Una etapa no se borra: se desactiva.
        </p>
      </header>
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      {aviso && (
        <p role="status" className={styles.aviso}>
          {aviso}
        </p>
      )}
      {!etapas ? (
        !error && <p className={styles.nota}>Cargando…</p>
      ) : (
        <PhoneTable>
          <table className={styles.etapas} aria-label="Etapas">
            <thead>
              <tr>
                <th scope="col">Nombre</th>
                <th scope="col">Orden</th>
                <th scope="col">Probabilidad (%)</th>
                <th scope="col">Resultado</th>
                <th scope="col">Estado</th>
                <th scope="col">
                  <span className={styles.oculto}>Acciones</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {etapas.map((e) => (
                <Fila key={e.id} etapa={e} ocupado={ocupado} onGuardar={guardar} />
              ))}
            </tbody>
          </table>
        </PhoneTable>
      )}
      <fieldset className={styles.nueva} aria-label="Nueva etapa">
        <legend>Nueva etapa</legend>
        <div className={styles.campo}>
          <label htmlFor="etapa-nombre">Nombre</label>
          <input id="etapa-nombre" className={styles.entrada} maxLength={40} value={nueva.nombre} onChange={cambiarNueva('nombre')} />
        </div>
        <div className={styles.campo}>
          <label htmlFor="etapa-orden">Orden</label>
          <input id="etapa-orden" type="number" min={0} max={10000} className={styles.entrada} value={nueva.orden} onChange={cambiarNueva('orden')} />
        </div>
        <div className={styles.campo}>
          <label htmlFor="etapa-probabilidad">Probabilidad</label>
          <input id="etapa-probabilidad" type="number" min={0} max={100} className={styles.entrada} value={nueva.probabilidad} onChange={cambiarNueva('probabilidad')} />
        </div>
        <div className={styles.campo}>
          <label htmlFor="etapa-resultado">Resultado</label>
          <select id="etapa-resultado" className={styles.select} value={nueva.resultado} onChange={cambiarNueva('resultado')}>
            {RESULTADOS.map((r) => (
              <option key={r.valor} value={r.valor}>
                {r.texto}
              </option>
            ))}
          </select>
        </div>
        <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado || !nuevaValida || !etapas} onClick={agregar}>
          Agregar
        </button>
      </fieldset>
    </div>
  );
}
