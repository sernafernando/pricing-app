import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import ModalTesla, { ModalAlert, ModalFooterButtons, ModalLoading } from '../ModalTesla';
import AltaPendiente from './AltaPendiente';
import { motivo } from '../whatsappBandeja/formato';
import styles from './ClienteAltaModal.module.css';

// Same text as the backend's 400, so the user reads one message whichever side catches it (S10).
const ENVIO_INCOMPLETO = 'Para envío, calle, localidad, CP y provincia son obligatorios';
const fichaUrl = (custId) => `/clientes?cliente=${custId}`;
const textoONull = (valor) => (valor.trim() ? valor.trim() : null);
// The free texts with a limit (`opciones.largos`, the backend's), by form field.
const CAMPOS_LARGOS = [
  ['nombre', 'nombre', 'El nombre'],
  ['direccion', 'direccion', 'La dirección'],
  ['localidad', 'localidad', 'La localidad'],
  ['codigoPostal', 'codigo_postal', 'El código postal'],
  ['telefono', 'telefono', 'El teléfono'],
];
// The create may exist in GBP: it is confirmed or resolved, never repeated.
const CODIGOS_PENDIENTE = ['gbp_incierto', 'registro_local_fallido', 'alta_por_confirmar'];
// The chat has a customer, or someone is creating it with another document: this create cannot go on.
const CODIGOS_CHAT_OCUPADO = ['chat_ya_vinculado', 'chat_con_alta_pendiente'];
const PADRON_ERROR = 'No se pudo consultar ARCA. Cargá los datos a mano.';

const CAMPOS_PERSONA = ['nombre', 'direccion', 'localidad', 'codigoPostal', 'provincia'];
/** ARCA A13 data -> form fields; only what ARCA has. Never the fiscal condition. */
const camposPadron = (persona) => {
  const campos = {
    nombre: persona.nombre,
    direccion: persona.direccion,
    localidad: persona.localidad,
    codigoPostal: persona.codigo_postal,
    provincia: persona.provincia_id != null ? String(persona.provincia_id) : null,
  };
  return Object.fromEntries(Object.entries(campos).filter(([, valor]) => valor));
};

/** The form with `campos` filled by ARCA or by the document's rule, remembered until the person edits them. */
const rellenar = (form, campos) => ({ ...form, ...campos, automaticos: { ...form.automaticos, ...campos } });
/** The form without the `campos` filled for the previous person; what was edited by hand stays. */
const sinAutomaticos = (form, nombreInicial = '', campos = Object.keys(form.automaticos)) => {
  const vacios = campos
    .filter((clave) => clave in form.automaticos && form[clave] === form.automaticos[clave])
    .map((clave) => [clave, clave === 'nombre' ? nombreInicial : '']);
  const quedan = Object.entries(form.automaticos).filter(([clave]) => !campos.includes(clave));
  return { ...form, ...Object.fromEntries(vacios), automaticos: Object.fromEntries(quedan) };
};

/** Several CUIT/CUIL for one DNI: the user picks which person it is. */
function PersonasPadron({ personas, onElegir }) {
  return (
    <div>
      <p className={styles.nota}>Hay varias personas con ese DNI en ARCA. Elegí cuál es:</p>
      <ul className={styles.existentes}>
        {personas.map((p) => (
          <li key={p.cuit} className={styles.existente}>
            <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => onElegir(p)}>
              {p.nombre || 'Sin nombre'} · {p.cuit}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The customers that already have the document (or the phone): number, name, document and their card (S3). */
function Existentes({ existentes, onElegido, onIrFicha }) {
  return (
    <ul className={styles.existentes}>
      {existentes.map((c) => (
        <li key={c.cust_id} className={styles.existente}>
          <span>
            <strong>N° {c.cust_id}</strong> · {[c.nombre, c.documento].filter(Boolean).join(' · ')}
          </span>
          <span className={styles.existenteAcciones}>
            <Link to={fichaUrl(c.cust_id)} onClick={onIrFicha} className="btn-tesla ghost sm">
              Ver ficha
            </Link>
            {onElegido && (
              <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => onElegido(c)}>
                Usar este cliente
              </button>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
}

/**
 * What the chat offers (`GET /whatsapp/chats/{id}/alta`): the customers that already have its phone, to use one instead
 * of creating another. `sugerencias` null: still asked.
 */
function ClientesDelTelefono({ sugerencias, onElegido, onIrFicha }) {
  if (sugerencias?.error) {
    return <p className={styles.nota}>No se pudo revisar si este teléfono ya es de un cliente. Buscalo antes de crear.</p>;
  }
  if (!sugerencias?.clientes?.length) return null;
  return (
    <div>
      <p className={styles.nota}>Este teléfono ya es de un cliente. Si es el mismo, usalo en lugar de crear otro:</p>
      <Existentes existentes={sugerencias.clientes} onElegido={onElegido} onIrFicha={onIrFicha} />
    </div>
  );
}

/** With each one's own Odoo key: this person has none that works. It can be got here, unless they lack its permission. */
function SinClaveOdoo({ clave, onActivada }) {
  const [activando, setActivando] = useState(false);
  const [error, setError] = useState(null);

  const activar = async () => {
    setActivando(true);
    setError(null);
    try {
      await api.post('/clientes/alta/odoo-key');
      onActivada();
    } catch (e) {
      setError(motivo(e, 'No se pudo activar tu clave. Probá de nuevo.'));
      setActivando(false);
    }
  };

  return (
    <div className={styles.form}>
      <ModalAlert type="warning">{clave.message}</ModalAlert>
      {clave.problem === 'no_key' && (
        <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={activar} disabled={activando}>
          {activando ? 'Activando...' : 'Activar mi clave'}
        </button>
      )}
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/** Values the customer wrote in the chat, each one filled only when the person accepts it. */
function Sugeridos({ texto, opciones, onUsar }) {
  if (!opciones.length) return null;
  return (
    <div className={styles.sugeridos}>
      <span className={styles.nota}>{texto}</span>
      {opciones.map((o) => (
        <button key={o.texto} type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => onUsar(o.valor)}>
          Usar {o.texto}
        </button>
      ))}
    </div>
  );
}

/**
 * "Nuevo cliente" (cargador-clientes S9a), shared by every placement. The document comes first: it is searched
 * (`GET /clientes/alta/buscar`) and, if it exists, the customer is shown instead of the form. Then the form
 * (`POST /clientes/alta`, S10). The parent mounts it only while open, so each opening starts fresh.
 *
 * The seller (gbp-ws-vendedores S1): GBP gives the new customer the seller of the GBP web-service user that creates
 * it. A creator with a seller of their own and without clientes.asignar_vendedor sees theirs read-only
 * (`vendedor_editable` false); anyone else picks one of the sellers with a GBP user, by default their own.
 *
 * - `onCreated(cliente)`: after a successful creation (`{cust_id, nombre, documento, odoo_estado, chat_vinculado}`).
 * - `onPendiente()`: optional; a create of the document is going on or waits for GBP, or stopped waiting here.
 * - `onChatOcupado(motivo)`: optional; the backend refused it because the chat has a customer or another create.
 * - `onElegido(existente)`: optional; when given, an existing customer can be picked ("Usar este cliente").
 * - `inicial`: optional prefill from a WhatsApp chat, `{telefono, nombre, vendedor, chatId}`. The name is a suggestion
 *   (ARCA's replaces it unless the person edited it), the seller counts when the creator may choose it, and the backend
 *   links the chat to the customer, now or when an unconfirmed create ends.
 * - `sugerencias`: optional `{clientes, documentos, emails}` of that chat, or `{error: true}`.
 * - `ctaCreado`: optional `{label, onClick(cliente)}` extra action once created.
 *
 * A create GBP may have made but Pricing could not confirm or save shows `AltaPendiente`, right after the create or when
 * its document is searched later: it is linked or released there, never created again.
 *
 * Without a valid Odoo key of their own (`opciones.access_problem`, only while each one uses theirs) the person is told on
 * opening and can only search; `POST /clientes/alta/odoo-key` gets the key there.
 *
 * A DNI (owner 21/12) is always Consumidor Final and a CUIT's tax condition is picked by the person: it is never looked
 * up. ARCA's Padrón A13 only prefills the identity (`GET /clientes/alta/padron`): one person fills the empty name and
 * address fields; several CUIT/CUIL are offered to pick; nothing found or a failure leaves the form for manual entry.
 */
export default function ClienteAltaModal({
  isOpen = true,
  onClose,
  onCreated,
  onElegido,
  onPendiente,
  onChatOcupado,
  inicial = {},
  sugerencias = null,
  ctaCreado,
}) {
  const [opciones, setOpciones] = useState(null);
  const [errorOpciones, setErrorOpciones] = useState(null);
  const [paso, setPaso] = useState('documento'); // documento | formulario | creado
  const [tipo, setTipo] = useState('DNI');
  const [numero, setNumero] = useState('');
  const [documento, setDocumento] = useState(''); // normalized digits, from the search
  const [existentes, setExistentes] = useState([]);
  const [form, setForm] = useState({
    nombre: inicial.nombre ?? '',
    condicion: '',
    telefono: inicial.telefono ?? '',
    email: '',
    paraEnvio: false,
    direccion: '',
    localidad: '',
    codigoPostal: '',
    provincia: '',
    vendedor: '',
    automaticos: {},
  });
  // An earlier create of the document to be confirmed in GBP: {mensaje} (null: the default text).
  const [pendiente, setPendiente] = useState(null);
  // Why this person cannot create one: {problem, message}.
  const [sinClave, setSinClave] = useState(null);
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [creado, setCreado] = useState(null);
  // ARCA A13 prefill of a DNI: {cargando, personas, motivo, cuit (the one applied)}.
  const [padron, setPadron] = useState(null);
  const consulta = useRef(0);
  const vendedorInicial = useRef(inicial.vendedor);
  // The name nobody typed: ARCA's replaces it.
  const nombreSugerido = Boolean(inicial.nombre) && form.nombre === inicial.nombre;

  useEffect(() => {
    let vigente = true;
    api
      .get('/clientes/alta/opciones')
      .then(({ data }) => {
        if (!vigente) return;
        setOpciones(data);
        setSinClave(data.access_problem ?? null);
        const delChat = data.vendedor_editable && data.vendedores.find((v) => v.sm_id === vendedorInicial.current);
        const elegido = delChat || data.vendedor;
        if (elegido) setForm((prev) => ({ ...prev, vendedor: String(elegido.sm_id) }));
      })
      .catch((e) => vigente && setErrorOpciones(motivo(e, 'No se pudieron cargar las opciones. Probá de nuevo.')));
    return () => {
      vigente = false;
    };
  }, []);

  const campo = (clave) => (e) => {
    const valor = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    setForm((prev) => ({ ...prev, [clave]: valor }));
  };

  const buscar = async () => {
    setOcupado(true);
    setError(null);
    setAviso(null);
    setPendiente(null);
    try {
      const { data } = await api.get('/clientes/alta/buscar', { params: { documento: numero } });
      setDocumento(data.documento);
      if (data.documento !== documento) setForm((prev) => sinAutomaticos(prev, inicial.nombre));
      setExistentes(data.existentes ?? []);
      if (data.alta_pendiente) {
        setPendiente({ mensaje: null });
      } else if (!data.existentes?.length && sinClave) {
        setError('Ese documento no tiene cliente. Para crearlo necesitás tu clave de Odoo.');
      } else if (!data.existentes?.length) {
        if (tipo === 'DNI') {
          setForm((prev) => (prev.condicion ? prev : rellenar(prev, { condicion: String(opciones.condicion_fiscal_dni) })));
        }
        setPaso('formulario');
        consultarPadron(data.documento);
      }
    } catch (e) {
      setError(motivo(e, 'No se pudo buscar el documento. Probá de nuevo.'));
    } finally {
      setOcupado(false);
    }
  };

  const consultarPadron = async (doc) => {
    const id = ++consulta.current;
    setPadron({ cargando: true, personas: [], motivo: null, cuit: null });
    try {
      const { data } = await api.get('/clientes/alta/padron', { params: { documento: doc } });
      if (id !== consulta.current) return;
      const personas = data.personas ?? [];
      if (personas.length === 1) {
        // Only the empty fields and the suggested name: what was typed, also meanwhile, stays.
        const campos = camposPadron(personas[0]);
        const libre = (prev, clave) => !String(prev[clave] ?? '').trim() || (clave === 'nombre' && prev.nombre === inicial.nombre);
        setForm((prev) => rellenar(prev, Object.fromEntries(Object.entries(campos).filter(([clave]) => libre(prev, clave)))));
      }
      setPadron({ cargando: false, personas, motivo: data.motivo ?? null, cuit: personas.length === 1 ? personas[0].cuit : null });
    } catch {
      if (id === consulta.current) setPadron({ cargando: false, personas: [], motivo: PADRON_ERROR, cuit: null });
    }
  };

  const elegirPersona = (persona) => {
    // Only the person's own fields: the condition is the document's.
    setForm((prev) => rellenar(sinAutomaticos(prev, inicial.nombre, CAMPOS_PERSONA), camposPadron(persona)));
    setPadron((prev) => ({ ...prev, cuit: persona.cuit }));
  };

  const cambiarDocumento = () => {
    consulta.current += 1;
    setPadron(null);
    setPaso('documento');
    setExistentes([]);
    setPendiente(null);
    setError(null);
    setAviso(null);
  };

  const validar = () => {
    if (!form.nombre.trim()) return 'El nombre es obligatorio';
    for (const [clave, campoApi, etiqueta] of CAMPOS_LARGOS) {
      const largo = opciones.largos?.[campoApi];
      if (largo && form[clave].trim().length > largo) return `${etiqueta} puede tener hasta ${largo} caracteres.`;
    }
    if (!form.condicion) return 'Elegí la condición fiscal';
    if (!form.vendedor) return 'Elegí el vendedor';
    if (form.paraEnvio && (!form.direccion.trim() || !form.localidad.trim() || !form.codigoPostal.trim() || !form.provincia)) {
      return ENVIO_INCOMPLETO;
    }
    return null;
  };

  const crear = async () => {
    const invalido = validar();
    setAviso(null);
    if (invalido) {
      setError(invalido);
      return;
    }
    setOcupado(true);
    setError(null);
    try {
      const { data } = await api.post('/clientes/alta', {
        documento_tipo: tipo,
        documento,
        nombre: form.nombre.trim(),
        condicion_fiscal_id: Number(form.condicion),
        para_envio: form.paraEnvio,
        direccion: textoONull(form.direccion),
        localidad: textoONull(form.localidad),
        codigo_postal: textoONull(form.codigoPostal),
        provincia_id: form.provincia ? Number(form.provincia) : null,
        telefono: textoONull(form.telefono),
        email: textoONull(form.email),
        sm_id: Number(form.vendedor),
        ...(inicial.chatId ? { whatsapp_chat_id: inicial.chatId } : {}),
      });
      setCreado(data);
      setPaso('creado');
      onCreated?.(data);
    } catch (e) {
      const data = e?.response?.data;
      if (e?.response?.status === 409 && data?.codigo === 'documento_existente') {
        // Someone created it meanwhile: back to the document step, showing who has it.
        setExistentes(data.existentes ?? []);
        setPaso('documento');
        setAviso(data.detail || 'Ya existe un cliente con ese documento');
      } else if (CODIGOS_PENDIENTE.includes(data?.codigo)) {
        setExistentes([]);
        setPaso('documento');
        setPendiente({ mensaje: data.detail || null });
        onPendiente?.();
      } else if (onChatOcupado && CODIGOS_CHAT_OCUPADO.includes(data?.codigo)) {
        onChatOcupado(data.detail);
      } else if (data?.codigo === 'sin_clave_odoo') {
        setSinClave({ problem: data.problem, message: data.detail });
      } else {
        setError(motivo(e, 'No se pudo crear el cliente. Probá de nuevo.'));
        if (data?.codigo === 'alta_en_curso') onPendiente?.();
      }
    } finally {
      setOcupado(false);
    }
  };

  const vinculado = (cliente) => {
    setPendiente(null);
    onPendiente?.();
    setCreado({ ...cliente, vinculado: true });
    setPaso('creado');
    onCreated?.(cliente);
  };

  // Free again: the search goes on to the form, with what was already typed.
  const liberado = () => {
    onPendiente?.();
    return buscar();
  };

  const habilitada = opciones?.habilitada === true;

  let footer;
  if (paso === 'creado') {
    footer = (
      <div className="btn-group-tesla right">
        <button type="button" className="btn-tesla ghost" onClick={onClose}>
          Cerrar
        </button>
        {ctaCreado && (
          <button type="button" className="btn-tesla outline-subtle-primary" onClick={() => ctaCreado.onClick(creado)}>
            {ctaCreado.label}
          </button>
        )}
      </div>
    );
  } else if (paso === 'formulario') {
    footer = (
      <ModalFooterButtons
        onCancel={onClose}
        onConfirm={crear}
        confirmText="Crear cliente"
        confirmLoading={ocupado}
        confirmDisabled={!habilitada || Boolean(sinClave)}
      />
    );
  } else {
    footer = <ModalFooterButtons onCancel={onClose} cancelText="Cerrar" />;
  }

  let cuerpo;
  if (errorOpciones) {
    cuerpo = <ModalAlert type="error">{errorOpciones}</ModalAlert>;
  } else if (!opciones) {
    cuerpo = <ModalLoading message="Cargando..." />;
  } else if (paso === 'creado') {
    cuerpo = (
      <div className={styles.form}>
        <ModalAlert type="success">
          Cliente {creado.vinculado ? 'vinculado' : 'creado'}: <strong>N° {creado.cust_id}</strong> · {creado.nombre}
        </ModalAlert>
        {creado.odoo_estado === 'pendiente' && (
          <p className={styles.nota}>Odoo se completa automáticamente en unos minutos, con el mismo número.</p>
        )}
        <Link to={fichaUrl(creado.cust_id)} onClick={onClose} className="btn-tesla outline-subtle-primary sm">
          Ver ficha
        </Link>
      </div>
    );
  } else {
    const enDocumento = paso === 'documento';
    const resolviendo = ocupado && pendiente !== null;
    cuerpo = (
      <div className={styles.form}>
        {!habilitada && (
          <ModalAlert type="warning">La creación de clientes todavía no está habilitada. Podés buscar un documento.</ModalAlert>
        )}
        {sinClave && (
          <SinClaveOdoo
            clave={sinClave}
            onActivada={() => {
              setSinClave(null);
              setError(null);
            }}
          />
        )}
        <div className={styles.documento}>
          <label className={styles.campo}>
            <span className={styles.required}>Tipo de documento</span>
            <select className={styles.select} value={tipo} onChange={(e) => setTipo(e.target.value)} disabled={!enDocumento || resolviendo}>
              {opciones.tipos_documento.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <label className={styles.campo}>
            <span className={styles.required}>Número de documento</span>
            <input
              className={styles.input}
              value={numero}
              onChange={(e) => {
                setNumero(e.target.value);
                setPendiente(null);
              }}
              onKeyDown={(e) => e.key === 'Enter' && enDocumento && numero.trim() && buscar()}
              disabled={!enDocumento || resolviendo}
              inputMode="numeric"
              autoFocus
            />
          </label>
          {enDocumento ? (
            <button type="button" className="btn-tesla outline-subtle-primary" onClick={buscar} disabled={ocupado || !numero.trim()}>
              Buscar
            </button>
          ) : (
            <button type="button" className="btn-tesla ghost" onClick={cambiarDocumento} disabled={ocupado}>
              Cambiar documento
            </button>
          )}
        </div>

        {enDocumento && (
          <Sugeridos
            texto="En el chat escribió:"
            opciones={(sugerencias?.documentos ?? []).map((d) => ({ texto: `${d.tipo} ${d.numero}`, valor: d }))}
            onUsar={(d) => {
              setTipo(d.tipo);
              setNumero(d.numero);
              setPendiente(null);
              setExistentes([]);
            }}
          />
        )}
        <ClientesDelTelefono sugerencias={sugerencias} onElegido={onElegido} onIrFicha={onClose} />

        {enDocumento && existentes.length > 0 && (
          <div>
            <p className={styles.nota}>{aviso || 'Ese documento ya tiene cliente. No se puede crear otro.'}</p>
            <Existentes existentes={existentes} onElegido={onElegido} onIrFicha={onClose} />
          </div>
        )}

        {enDocumento && pendiente && (
          <AltaPendiente
            documento={documento}
            mensaje={pendiente.mensaje}
            onVinculado={vinculado}
            onLiberado={liberado}
            onOcupado={setOcupado}
          />
        )}

        {!enDocumento && padron && (
          <>
            {padron.cargando && <p className={styles.nota}>Buscando datos en ARCA...</p>}
            {padron.motivo && <p className={styles.nota}>{padron.motivo}</p>}
            {padron.personas.length > 1 && (
              <PersonasPadron personas={padron.personas} onElegir={elegirPersona} />
            )}
            {padron.cuit && (
              <p className={styles.nota}>
                Datos de ARCA (CUIT/CUIL {padron.cuit}).{' '}
                {tipo === 'DNI' ? 'Revisalos; la condición fiscal sigue en Consumidor Final.' : 'Revisalos. Elegí la condición fiscal.'}
              </p>
            )}
          </>
        )}

        {!enDocumento && (
          <>
            <label className={styles.campo}>
              <span className={styles.required}>Nombre</span>
              <input className={styles.input} value={form.nombre} onChange={campo('nombre')} maxLength={100} />
            </label>
            {nombreSugerido && <p className={styles.nota}>Es el nombre de WhatsApp: revisalo antes de crear.</p>}
            <label className={styles.campo}>
              <span className={styles.required}>Condición fiscal</span>
              <select className={styles.select} value={form.condicion} onChange={campo('condicion')}>
                <option value="">Seleccionar...</option>
                {opciones.condiciones_fiscales.map((c) => (
                  <option key={c.fc_id} value={c.fc_id}>
                    {c.fc_desc}
                  </option>
                ))}
              </select>
            </label>
            {opciones.vendedor_editable ? (
              <label className={styles.campo}>
                <span className={styles.required}>Vendedor</span>
                <select className={styles.select} value={form.vendedor} onChange={campo('vendedor')}>
                  <option value="">Seleccionar...</option>
                  {opciones.vendedores.map((v) => (
                    <option key={v.sm_id} value={v.sm_id}>
                      {v.nombre || `Vendedor ${v.sm_id}`}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <label className={styles.campo}>
                <span>Vendedor</span>
                <input className={styles.input} value={opciones.vendedor?.nombre || ''} readOnly />
              </label>
            )}
            <div className={styles.fila}>
              <label className={styles.campo}>
                <span>Teléfono</span>
                <input className={styles.input} value={form.telefono} onChange={campo('telefono')} type="tel" />
              </label>
              <label className={styles.campo}>
                <span>Email</span>
                <input className={styles.input} value={form.email} onChange={campo('email')} type="email" />
              </label>
            </div>
            <Sugeridos
              texto="En el chat escribió:"
              opciones={(sugerencias?.emails ?? []).filter((e) => e !== form.email).map((e) => ({ texto: e, valor: e }))}
              onUsar={(email) => setForm((prev) => ({ ...prev, email }))}
            />
            <label className={styles.check}>
              <input type="checkbox" checked={form.paraEnvio} onChange={campo('paraEnvio')} />
              <span>Para envío</span>
            </label>
            <p className={styles.nota}>
              {form.paraEnvio
                ? 'Para envío, calle, localidad, CP y provincia son obligatorios.'
                : 'La dirección es opcional si no es para envío.'}
            </p>
            <label className={styles.campo}>
              <span className={form.paraEnvio ? styles.required : ''}>Calle y número</span>
              <input className={styles.input} value={form.direccion} onChange={campo('direccion')} />
            </label>
            <div className={styles.fila}>
              <label className={styles.campo}>
                <span className={form.paraEnvio ? styles.required : ''}>Localidad</span>
                <input className={styles.input} value={form.localidad} onChange={campo('localidad')} />
              </label>
              <label className={styles.campo}>
                <span className={form.paraEnvio ? styles.required : ''}>Código postal</span>
                <input className={styles.input} value={form.codigoPostal} onChange={campo('codigoPostal')} />
              </label>
            </div>
            <label className={styles.campo}>
              <span className={form.paraEnvio ? styles.required : ''}>Provincia</span>
              <select className={styles.select} value={form.provincia} onChange={campo('provincia')}>
                <option value="">Seleccionar...</option>
                {opciones.provincias.map((p) => (
                  <option key={p.state_id} value={p.state_id}>
                    {p.state_desc}
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
      </div>
    );
  }

  return (
    <ModalTesla isOpen={isOpen} onClose={onClose} title="Nuevo cliente" size="md" footer={footer}>
      {cuerpo}
    </ModalTesla>
  );
}
