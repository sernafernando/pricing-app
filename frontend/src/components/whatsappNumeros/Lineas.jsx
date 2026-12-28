import { useEffect, useId, useState } from 'react';
import { Plus } from 'lucide-react';
import api from '../../services/api';
import { useAuthStore } from '../../store/authStore';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import { motivo } from '../whatsappBandeja/formato';
import styles from './Lineas.module.css';

const FECHA = new Intl.DateTimeFormat('es-AR', { dateStyle: 'short', timeZone: 'America/Argentina/Buenos_Aires' });
const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;

const MOTIVOS = {
  invalido: 'no es un número de teléfono',
  interno: 'es un número interno, no puede ser familiar',
  vinculado: 'su chat está vinculado a un cliente (desvinculalo primero y volvé a cargarlo)',
};

/** The toast of a pre-load: what was added and what was already there, then every number not loaded and why. */
function resumenPrecarga(label, data) {
  const rechazados = data.rechazados ?? [];
  const partes = [plural(data.agregados, 'agregado', 'agregados'), `${data.ya_estaban} ${data.ya_estaban === 1 ? 'ya estaba' : 'ya estaban'}`];
  if (rechazados.length > 0) partes.push(`${rechazados.length} no se ${rechazados.length === 1 ? 'cargó' : 'cargaron'}`);
  return {
    mensaje: `Familiares de ${label}: ${partes.join(', ')}`,
    detalle: rechazados.map((r) => `•••• ${r.ultimos4}: ${MOTIVOS[r.motivo] ?? 'no se pudo cargar'}`),
    detalleTitulo: 'Números que no se cargaron',
  };
}

/**
 * The familiar numbers of a line: the admin gets the last 4 digits and may remove any of them by id; the line's owner
 * gets the number and may remove his own.
 * An inherited mark (`heredado`, made under a previous owner) hides its chat from everyone, the new owner included,
 * until the owner adopts it (he sees the chat) or releases it (a normal chat again).
 */
function Familiares({ linea, esDuenio, version, guardar, ocupado }) {
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState(null);
  // Quitar and Liberar re-expose a familiar chat to whoever reads the line: they ask first, like the chat panel.
  const [pregunta, setPregunta] = useState(null);
  useEffect(() => {
    let vigente = true;
    api
      .get(`/whatsapp/lineas/${linea.phone_id}/familiares`)
      .then(({ data }) => {
        if (!vigente) return;
        setDatos(data);
        setError(null);
      })
      .catch((e) => vigente && setError(motivo(e, 'No se pudo leer la lista.')));
    return () => {
      vigente = false;
    };
  }, [linea.phone_id, version]);

  if (error) return <p className={styles.nota}>{error}</p>;
  if (!datos) return <p className={styles.nota}>Cargando…</p>;
  if (datos.items.length === 0) return <p className={styles.nota}>No hay familiares cargados.</p>;
  const confirmar = () => {
    const { f, mensaje } = pregunta;
    setPregunta(null);
    guardar(() => api.delete(`/whatsapp/lineas/${linea.phone_id}/familiares/${f.id}`), mensaje);
  };
  return (
    <>
      <ul className={styles.familiares} aria-label={`Familiares de ${linea.label}`}>
        {datos.items.map((f) => {
          const numero = f.numero ? `+${f.numero}` : `•••• ${f.ultimos4}`;
          return (
            <li key={f.id}>
              <span className={styles.numero}>{numero}</span>
              <span className={styles.nota}>
                {[f.cargado_por?.nombre, f.creado_en && FECHA.format(new Date(f.creado_en))].filter(Boolean).join(' · ')}
              </span>
              {f.heredado && <span className={styles.nota}>Heredado: oculto para todos hasta que el dueño lo revise</span>}
              {f.heredado && esDuenio && (
                <>
                  <button
                    type="button"
                    className="btn-tesla outline-subtle-primary sm"
                    aria-label={`Adoptar ${numero}`}
                    disabled={ocupado}
                    onClick={() =>
                      guardar(() => api.post(`/whatsapp/lineas/${linea.phone_id}/familiares/${f.id}/adoptar`, {}), `${numero}: ahora es tu familiar`)
                    }
                  >
                    Adoptar
                  </button>
                  <button
                    type="button"
                    className="btn-tesla ghost sm"
                    aria-label={`Liberar ${numero}`}
                    disabled={ocupado}
                    onClick={() =>
                      setPregunta({
                        f,
                        titulo: `Liberar ${numero}`,
                        boton: 'Liberar',
                        texto: 'El chat vuelve a ser un chat común: quien lea esta línea va a poder verlo otra vez (administradores y quien te cubra por vacaciones).',
                        mensaje: `${numero}: vuelve a ser un chat común`,
                      })
                    }
                  >
                    Liberar
                  </button>
                </>
              )}
              {/* The owner removes his own marks (his inherited ones he adopts or releases); whatsapp.config, who
                  reaches this tab, removes any of them by id (owner decision 2026-12-11), seeing only the last 4. */}
              {(!esDuenio || !f.heredado) && (
                <button
                  type="button"
                  className="btn-tesla ghost sm"
                  aria-label={`Quitar ${numero}`}
                  disabled={ocupado}
                  onClick={() =>
                    setPregunta({
                      f,
                      titulo: `Quitar ${numero}`,
                      boton: 'Quitar',
                      texto: esDuenio
                        ? 'Quien lea esta línea va a poder ver ese chat otra vez: administradores y quien te cubra por vacaciones.'
                        : 'El chat de ese número deja de estar oculto: quien lea esta línea va a poder verlo, administradores incluidos.',
                      mensaje: `${numero} ya no es familiar`,
                    })
                  }
                >
                  Quitar
                </button>
              )}
            </li>
          );
        })}
      </ul>
      <ModalTesla
        isOpen={pregunta !== null}
        onClose={() => setPregunta(null)}
        title={pregunta?.titulo ?? ''}
        size="sm"
        closeOnOverlay={false}
        footer={<ModalFooterButtons onCancel={() => setPregunta(null)} onConfirm={confirmar} confirmText={pregunta?.boton ?? ''} />}
      >
        <p className={styles.nota}>{pregunta?.texto}</p>
      </ModalTesla>
    </>
  );
}

function Linea({ linea, duenios, guardar, version, ocupado, onPreguntarActivar }) {
  const ids = useId();
  const usuarioActual = useAuthStore((state) => state.user?.id);
  const esDuenio = linea.owner != null && linea.owner.usuario_id === usuarioActual;
  const [numeros, setNumeros] = useState('');
  // The name being typed; null = untouched, so a reloaded line shows its saved name.
  const [nombreEditado, setNombreEditado] = useState(null);
  const nombre = nombreEditado ?? linea.label;
  const nombreNuevo = nombre.trim();
  const renombrar = async () => {
    const ok = await guardar(() => api.patch(`/whatsapp/lineas/${linea.phone_id}`, { label: nombreNuevo }), `Nombre de la línea: ${nombreNuevo}`);
    if (ok) setNombreEditado(null);
  };
  // The line's own number, the same way: the only phone that may be linked to it.
  const [numeroEditado, setNumeroEditado] = useState(null);
  const numero = numeroEditado ?? (linea.numero ? `+${linea.numero}` : '');
  const numeroCambio = numeroEditado != null && /\d/.test(numero) && numero.replace(/\D/g, '') !== (linea.numero ?? '');
  const guardarNumero = async () => {
    const valor = numero.trim();
    const ok = await guardar(
      () => api.patch(`/whatsapp/lineas/${linea.phone_id}`, { numero: valor }),
      valor ? `Número de ${linea.label} guardado` : `${linea.label} quedó sin número`,
    );
    if (ok) setNumeroEditado(null);
  };
  const [verLista, setVerLista] = useState(false);
  // What asks first: {tipo: 'duenio', usuarioId, nombre} | {tipo: 'cargar', lista} | {tipo: 'desactivar'}.
  const [pregunta, setPregunta] = useState(null);
  const listaNumeros = () =>
    numeros
      .split('\n')
      .map((n) => n.trim())
      .filter(Boolean);

  const preguntarDuenio = (valor) => {
    const usuarioId = valor === '' ? null : Number(valor);
    const nombre = duenios.find((d) => d.usuario_id === usuarioId)?.nombre ?? null;
    setPregunta({ tipo: 'duenio', usuarioId, nombre });
  };
  const cambiarDuenio = ({ usuarioId, nombre }) =>
    guardar(() => api.patch(`/whatsapp/lineas/${linea.phone_id}`, { owner_usuario_id: usuarioId }), `Dueño de ${linea.label}: ${nombre ?? 'sin dueño'}`);
  const cargar = async (lista) => {
    const ok = await guardar(
      () => api.post(`/whatsapp/lineas/${linea.phone_id}/familiares`, { numeros: lista }),
      ({ data }) => resumenPrecarga(linea.label, data),
    );
    if (ok) setNumeros('');
  };
  const confirmar = () => {
    const actual = pregunta;
    setPregunta(null);
    if (actual.tipo === 'duenio') cambiarDuenio(actual);
    else if (actual.tipo === 'cargar') cargar(actual.lista);
    else activar(false);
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
        <button
          type="button"
          className="btn-tesla outline-subtle-primary sm"
          disabled={ocupado}
          onClick={() => (linea.activa ? setPregunta({ tipo: 'desactivar' }) : activar(true))}
        >
          {linea.activa ? 'Desactivar' : 'Activar'}
        </button>
      </header>
      <div className={styles.campo}>
        <label htmlFor={`${ids}-nombre`}>Nombre de la línea</label>
        <div className={styles.acciones}>
          <input
            id={`${ids}-nombre`}
            className={styles.nombre}
            value={nombre}
            maxLength={100}
            disabled={ocupado}
            onChange={(e) => setNombreEditado(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && nombreNuevo && nombreNuevo !== linea.label && renombrar()}
          />
          <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado || !nombreNuevo || nombreNuevo === linea.label} onClick={renombrar}>
            Guardar nombre
          </button>
        </div>
      </div>
      <div className={styles.campo}>
        <label htmlFor={`${ids}-numero`}>Número de la línea</label>
        <div className={styles.acciones}>
          <input
            id={`${ids}-numero`}
            className={styles.nombre}
            type="tel"
            value={numero}
            maxLength={40}
            placeholder="Con código de área"
            disabled={ocupado}
            onChange={(e) => setNumeroEditado(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && numeroCambio && guardarNumero()}
          />
          <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado || !numeroCambio} onClick={guardarNumero}>
            Guardar número
          </button>
        </div>
        <p className={styles.nota}>
          {linea.numero ? 'Solo se guardan los chats del celular con este número.' : 'Falta: sin el número no se puede vincular el celular desde Pricing, y si la línea no venía funcionando no se guardan ni se envían mensajes.'}
        </p>
      </div>
      <div className={styles.campo}>
        <label htmlFor={`${ids}-duenio`}>Dueño de la línea</label>
        <select id={`${ids}-duenio`} className={styles.select} value={linea.owner?.usuario_id ?? ''} disabled={ocupado} onChange={(e) => preguntarDuenio(e.target.value)}>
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
        <button
          type="button"
          className="btn-tesla outline-subtle-primary sm"
          disabled={ocupado || !numeros.trim()}
          onClick={() => setPregunta({ tipo: 'cargar', lista: listaNumeros() })}
        >
          Cargar familiares
        </button>
        {linea.familiares > 0 && (
          <button type="button" className="btn-tesla ghost sm" aria-expanded={verLista} onClick={() => setVerLista((v) => !v)}>
            {verLista ? 'Ocultar familiares' : `Ver familiares (${linea.familiares})`}
          </button>
        )}
      </div>
      {verLista && <Familiares linea={linea} esDuenio={esDuenio} version={version} guardar={guardar} ocupado={ocupado} />}
      <ModalTesla
        isOpen={pregunta != null}
        onClose={() => setPregunta(null)}
        title={
          pregunta?.tipo === 'duenio'
            ? `Cambiar el dueño de ${linea.label}`
            : pregunta?.tipo === 'cargar'
              ? `Cargar familiares de ${linea.label}`
              : `Desactivar ${linea.label}`
        }
        size="sm"
        closeOnOverlay={false}
        footer={
          <ModalFooterButtons
            onCancel={() => setPregunta(null)}
            onConfirm={confirmar}
            confirmText={pregunta?.tipo === 'duenio' ? 'Cambiar dueño' : pregunta?.tipo === 'cargar' ? 'Cargar' : 'Desactivar'}
          />
        }
      >
        {pregunta?.tipo === 'duenio' && (
          <>
            <p className={styles.nota}>
              {linea.familiares > 0
                ? `Los ${plural(linea.familiares, 'familiar', 'familiares')} de ${linea.label} quedan ocultos para todos, también para ${pregunta.nombre ?? 'el nuevo dueño'}, hasta que el nuevo dueño revise cada uno (Adoptar o Liberar).`
                : `${pregunta.nombre ?? 'Nadie'} va a ser el dueño de ${linea.label}.`}
              {pregunta.usuarioId == null && ' Sin dueño, nadie puede marcar ni ver familiares en esta línea.'}
            </p>
            {pregunta.usuarioId != null && pregunta.usuarioId === usuarioActual && (
              <p className={styles.nota}>
                Si te asignás la línea vos, no vas a poder revisar los heredados: otra persona con permiso de configuración tiene que asignártela.
              </p>
            )}
          </>
        )}
        {pregunta?.tipo === 'cargar' && (
          <p className={styles.nota}>
            Vas a cargar {plural(pregunta.lista.length, 'número', 'números')} como familiares de {linea.label}: sus chats solo los va a ver el dueño de la
            línea. Solo el dueño de la línea o quien configura WhatsApp puede quitarlos, así que revisá que estén bien escritos.
          </p>
        )}
        {pregunta?.tipo === 'desactivar' && (
          <p className={styles.nota}>Se deja de leer la línea: no entran mensajes nuevos hasta que la actives otra vez.</p>
        )}
      </ModalTesla>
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
  const [errorDuenios, setErrorDuenios] = useState(null);
  const [error, setError] = useState(null);
  const [nueva, setNueva] = useState(null); // {session, label, owner}
  const [preguntaActivar, setPreguntaActivar] = useState(null); // {linea, detalle}

  useEffect(() => {
    let vigente = true;
    api
      .get('/whatsapp/lineas')
      .then(({ data }) => vigente && setLineas(data))
      .catch((e) => vigente && setError(motivo(e, 'No se pudieron leer las líneas.')));
    return () => {
      vigente = false;
    };
  }, [version]);
  useEffect(() => {
    let vigente = true;
    api
      .get('/whatsapp/lineas/duenios-posibles')
      .then(({ data }) => vigente && setDuenios(data))
      .catch((e) => {
        if (!vigente) return;
        setDuenios([]);
        setErrorDuenios(`No se pudieron leer los posibles dueños: ${motivo(e, 'probá de nuevo más tarde.')}`);
      });
    return () => {
      vigente = false;
    };
  }, []);

  const crear = async () => {
    const cuerpo = { session: nueva.session.trim(), label: nueva.label.trim(), owner_usuario_id: nueva.owner === '' ? null : Number(nueva.owner) };
    if (nueva.numero.trim()) cuerpo.numero = nueva.numero.trim();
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
        <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado} onClick={() => setNueva({ session: '', label: '', owner: '', numero: '' })}>
          <Plus size={14} aria-hidden="true" /> Nueva línea
        </button>
      </div>
      {error && <p className={styles.nota}>{error}</p>}
      {errorDuenios && <p className={styles.nota}>{errorDuenios}</p>}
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
              <input id="linea-nueva-sesion" className={styles.entrada} value={nueva.session} maxLength={100} onChange={(e) => setNueva({ ...nueva, session: e.target.value })} />
            </div>
            <div className={styles.campo}>
              <label htmlFor="linea-nueva-nombre">Nombre</label>
              <input id="linea-nueva-nombre" className={styles.entrada} value={nueva.label} maxLength={100} onChange={(e) => setNueva({ ...nueva, label: e.target.value })} />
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
            <div className={styles.campo}>
              <label htmlFor="linea-nueva-numero">Número (con código de área)</label>
              <input id="linea-nueva-numero" type="tel" className={styles.entrada} value={nueva.numero} maxLength={40} onChange={(e) => setNueva({ ...nueva, numero: e.target.value })} />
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
