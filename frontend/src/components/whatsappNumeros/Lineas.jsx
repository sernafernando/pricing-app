import { useEffect, useId, useState } from 'react';
import { Plus } from 'lucide-react';
import api from '../../services/api';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import styles from './Lineas.module.css';

const FECHA = new Intl.DateTimeFormat('es-AR', { dateStyle: 'short', timeZone: 'America/Argentina/Buenos_Aires' });
const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;

/** The familiar numbers of a line: the admin gets the last 4 digits; the line's owner the number, and may remove it. */
function Familiares({ linea, version, guardar, ocupado }) {
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let vigente = true;
    api
      .get(`/whatsapp/lineas/${linea.phone_id}/familiares`)
      .then(({ data }) => vigente && setDatos(data))
      .catch(() => vigente && setError('No se pudo leer la lista.'));
    return () => {
      vigente = false;
    };
  }, [linea.phone_id, version]);

  if (error) return <p className={styles.nota}>{error}</p>;
  if (!datos) return <p className={styles.nota}>Cargando…</p>;
  if (datos.items.length === 0) return <p className={styles.nota}>No hay familiares cargados.</p>;
  return (
    <ul className={styles.familiares} aria-label={`Familiares de ${linea.label}`}>
      {datos.items.map((f) => {
        const numero = f.numero ? `+${f.numero}` : `•••• ${f.ultimos4}`;
        return (
          <li key={f.id}>
            <span className={styles.numero}>{numero}</span>
            <span className={styles.nota}>
              {[f.cargado_por?.nombre, f.creado_en && FECHA.format(new Date(f.creado_en))].filter(Boolean).join(' · ')}
            </span>
            {f.numero && (
              <button
                type="button"
                className="btn-tesla ghost sm"
                aria-label={`Quitar ${numero}`}
                disabled={ocupado}
                onClick={() => guardar(() => api.delete(`/whatsapp/lineas/${linea.phone_id}/familiares/${f.id}`), `${numero} ya no es familiar`)}
              >
                Quitar
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function Linea({ linea, duenios, guardar, version, ocupado, onPreguntarActivar }) {
  const ids = useId();
  const [numeros, setNumeros] = useState('');
  const [verLista, setVerLista] = useState(false);

  const cambiarDuenio = (valor) => {
    const usuarioId = valor === '' ? null : Number(valor);
    const nombre = duenios.find((d) => d.usuario_id === usuarioId)?.nombre ?? 'sin dueño';
    guardar(() => api.patch(`/whatsapp/lineas/${linea.phone_id}`, { owner_usuario_id: usuarioId }), `Dueño de ${linea.label}: ${nombre}`);
  };
  const cargar = async () => {
    const lista = numeros
      .split('\n')
      .map((n) => n.trim())
      .filter(Boolean);
    const ok = await guardar(
      () => api.post(`/whatsapp/lineas/${linea.phone_id}/familiares`, { numeros: lista }),
      ({ data }) =>
        `Familiares de ${linea.label}: ${plural(data.agregados, 'agregado', 'agregados')}, ${data.ya_estaban} ya estaban, ${plural(data.invalidos, 'inválido', 'inválidos')}`,
    );
    if (ok) setNumeros('');
  };
  const activar = (activa) =>
    guardar(
      async () => {
        try {
          return await api.patch(`/whatsapp/lineas/${linea.phone_id}`, { activa });
        } catch (e) {
          const data = e?.response?.data;
          if (activa && e?.response?.status === 409 && data?.codigo === 'sin_familiares') {
            onPreguntarActivar(linea, data.detail);
            throw Object.assign(e, { silencioso: true });
          }
          throw e;
        }
      },
      activa ? `${linea.label} activada` : `${linea.label} desactivada`,
    );

  return (
    <section className={styles.linea} aria-label={`Línea ${linea.label}`}>
      <header className={styles.cabecera}>
        <h3>{linea.label}</h3>
        <span className={styles.sesion}>{linea.session}</span>
        <span className={linea.activa ? styles.activa : styles.inactiva}>{linea.activa ? 'Activa' : 'Inactiva'}</span>
        <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado} onClick={() => activar(!linea.activa)}>
          {linea.activa ? 'Desactivar' : 'Activar'}
        </button>
      </header>
      <div className={styles.campo}>
        <label htmlFor={`${ids}-duenio`}>Dueño de la línea</label>
        <select id={`${ids}-duenio`} className={styles.select} value={linea.owner?.usuario_id ?? ''} disabled={ocupado} onChange={(e) => cambiarDuenio(e.target.value)}>
          <option value="">Sin dueño (línea compartida)</option>
          {duenios.map((d) => (
            <option key={d.usuario_id} value={d.usuario_id}>
              {d.nombre}
            </option>
          ))}
        </select>
        {!linea.owner && <p className={styles.nota}>Sin dueño: los familiares no los ve nadie. Para que alguien los vea, elegí el dueño.</p>}
      </div>
      <p className={styles.nota}>{plural(linea.familiares, 'familiar cargado', 'familiares cargados')}</p>
      <div className={styles.campo}>
        <label htmlFor={`${ids}-numeros`}>Cargar familiares de {linea.label}</label>
        <textarea
          id={`${ids}-numeros`}
          className={styles.texto}
          rows={3}
          placeholder="Un número por renglón, con código de área"
          value={numeros}
          disabled={ocupado}
          onChange={(e) => setNumeros(e.target.value)}
        />
        <p className={styles.nota}>Solo el dueño los ve completos; acá quedan con los últimos 4 dígitos.</p>
      </div>
      <div className={styles.acciones}>
        <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado || !numeros.trim()} onClick={cargar}>
          Cargar familiares
        </button>
        {linea.familiares > 0 && (
          <button type="button" className="btn-tesla ghost sm" aria-expanded={verLista} onClick={() => setVerLista((v) => !v)}>
            {verLista ? 'Ocultar familiares' : `Ver familiares (${linea.familiares})`}
          </button>
        )}
      </div>
      {verLista && <Familiares linea={linea} version={version} guardar={guardar} ocupado={ocupado} />}
    </section>
  );
}

/**
 * Líneas (whatsapp-familiar-plan F4, `whatsapp.config`): every WhatsApp line with its owner, state and familiar
 * count. A new line starts inactive so its familiar numbers are loaded before anything is read; activating with none
 * asks first. Changes go through the page's `guardar` (its toast and error line).
 */
export default function Lineas({ guardar, version, ocupado }) {
  const [lineas, setLineas] = useState(null);
  const [duenios, setDuenios] = useState([]);
  const [error, setError] = useState(null);
  const [nueva, setNueva] = useState(null); // {session, label, owner}
  const [preguntaActivar, setPreguntaActivar] = useState(null); // {linea, detalle}

  useEffect(() => {
    let vigente = true;
    api
      .get('/whatsapp/lineas')
      .then(({ data }) => vigente && setLineas(data))
      .catch(() => vigente && setError('No se pudieron leer las líneas.'));
    return () => {
      vigente = false;
    };
  }, [version]);
  useEffect(() => {
    api
      .get('/whatsapp/lineas/duenios-posibles')
      .then(({ data }) => setDuenios(data))
      .catch(() => setDuenios([]));
  }, []);

  const crear = async () => {
    const cuerpo = { session: nueva.session.trim(), label: nueva.label.trim(), owner_usuario_id: nueva.owner === '' ? null : Number(nueva.owner) };
    const ok = await guardar(() => api.post('/whatsapp/lineas', cuerpo), `Línea ${cuerpo.label} creada (inactiva)`);
    if (ok) setNueva(null);
  };
  const activarIgual = () => {
    const { linea } = preguntaActivar;
    setPreguntaActivar(null);
    guardar(() => api.patch(`/whatsapp/lineas/${linea.phone_id}`, { activa: true, confirmar_sin_familiares: true }), `${linea.label} activada`);
  };

  return (
    <section className={styles.lineas} aria-label="Líneas">
      <div className={styles.encabezado}>
        <p className={styles.nota}>
          Cada línea puede tener un dueño. Los chats que el dueño marca como familiares solo los ve él. Antes de activar la línea de un vendedor,
          cargá sus familiares.
        </p>
        <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado} onClick={() => setNueva({ session: '', label: '', owner: '' })}>
          <Plus size={14} aria-hidden="true" /> Nueva línea
        </button>
      </div>
      {error && <p className={styles.nota}>{error}</p>}
      {!lineas && !error && <p className={styles.nota}>Cargando…</p>}
      {lineas?.map((l) => (
        <Linea
          key={l.phone_id}
          linea={l}
          duenios={duenios}
          guardar={guardar}
          version={version}
          ocupado={ocupado}
          onPreguntarActivar={(linea, detalle) => setPreguntaActivar({ linea, detalle })}
        />
      ))}

      <ModalTesla
        isOpen={nueva != null}
        onClose={() => setNueva(null)}
        title="Nueva línea"
        size="sm"
        closeOnOverlay={false}
        footer={
          <ModalFooterButtons
            onCancel={() => setNueva(null)}
            onConfirm={crear}
            confirmText="Crear"
            confirmLoading={ocupado}
            confirmDisabled={!nueva?.session.trim() || !nueva?.label.trim()}
          />
        }
      >
        {nueva && (
          <>
            <div className={styles.campo}>
              <label htmlFor="linea-nueva-sesion">Sesión de WAHA</label>
              <input id="linea-nueva-sesion" className={styles.entrada} value={nueva.session} maxLength={60} onChange={(e) => setNueva({ ...nueva, session: e.target.value })} />
            </div>
            <div className={styles.campo}>
              <label htmlFor="linea-nueva-nombre">Nombre</label>
              <input id="linea-nueva-nombre" className={styles.entrada} value={nueva.label} maxLength={60} onChange={(e) => setNueva({ ...nueva, label: e.target.value })} />
            </div>
            <div className={styles.campo}>
              <label htmlFor="linea-nueva-duenio">Dueño</label>
              <select id="linea-nueva-duenio" className={styles.select} value={nueva.owner} onChange={(e) => setNueva({ ...nueva, owner: e.target.value })}>
                <option value="">Sin dueño (línea compartida)</option>
                {duenios.map((d) => (
                  <option key={d.usuario_id} value={d.usuario_id}>
                    {d.nombre}
                  </option>
                ))}
              </select>
            </div>
            <p className={styles.nota}>Se crea inactiva: no se lee nada hasta que la actives. Cargá antes los familiares del dueño.</p>
          </>
        )}
      </ModalTesla>

      <ModalTesla
        isOpen={preguntaActivar != null}
        onClose={() => setPreguntaActivar(null)}
        title="Activar sin familiares"
        size="sm"
        closeOnOverlay={false}
        footer={<ModalFooterButtons onCancel={() => setPreguntaActivar(null)} onConfirm={activarIgual} confirmText="Activar igual" />}
      >
        <p className={styles.nota}>
          {preguntaActivar?.detalle || 'La línea no tiene familiares cargados.'} Al activarla, quien lea la línea va a ver todos sus chats hasta que el dueño
          marque sus familiares.
        </p>
      </ModalTesla>
    </section>
  );
}
