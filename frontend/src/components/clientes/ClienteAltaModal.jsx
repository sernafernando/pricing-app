import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import ModalTesla, { ModalAlert, ModalFooterButtons, ModalLoading } from '../ModalTesla';
import { motivo } from '../whatsappBandeja/formato';
import styles from './ClienteAltaModal.module.css';

// Same text as the backend's 400, so the user reads one message whichever side catches it (S10).
const ENVIO_INCOMPLETO = 'Para envío, calle, localidad, CP y provincia son obligatorios';
const fichaUrl = (custId) => `/clientes?cliente=${custId}`;
const textoONull = (valor) => (valor.trim() ? valor.trim() : null);

/** The customers that already have the document: number, name, document and their card (never a duplicate, S3). */
function Existentes({ existentes, onElegido, onIrFicha }) {
  return (
    <ul className={styles.existentes}>
      {existentes.map((c) => (
        <li key={c.cust_id} className={styles.existente}>
          <span>
            <strong>N° {c.cust_id}</strong> · {c.nombre} · {c.documento}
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
 * "Nuevo cliente" (cargador-clientes S9a), shared by every placement. The document comes first: it is searched
 * (`GET /clientes/alta/buscar`) and, if it exists, the customer is shown instead of the form. Then the form
 * (`POST /clientes/alta`, S10). The parent mounts it only while open, so each opening starts fresh.
 *
 * The seller (gbp-ws-vendedores S1): GBP gives the new customer the seller of the GBP web-service user that creates
 * it. A creator with a seller of their own and without clientes.asignar_vendedor sees theirs read-only
 * (`vendedor_editable` false); anyone else picks one of the sellers with a GBP user, by default their own.
 *
 * - `onCreated(cliente)`: after a successful creation (`{cust_id, nombre, documento, odoo_estado}`).
 * - `onElegido(existente)`: optional; when given, an existing customer can be picked ("Usar este cliente").
 * - `inicial`: optional prefill `{telefono, nombre}` (e.g. from a WhatsApp chat).
 * - `ctaCreado`: optional `{label, onClick(cliente)}` extra action once created.
 */
export default function ClienteAltaModal({ isOpen = true, onClose, onCreated, onElegido, inicial = {}, ctaCreado }) {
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
  });
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [creado, setCreado] = useState(null);

  useEffect(() => {
    let vigente = true;
    api
      .get('/clientes/alta/opciones')
      .then(({ data }) => {
        if (!vigente) return;
        setOpciones(data);
        if (data.vendedor) setForm((prev) => ({ ...prev, vendedor: String(data.vendedor.sm_id) }));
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
    try {
      const { data } = await api.get('/clientes/alta/buscar', { params: { documento: numero } });
      setDocumento(data.documento);
      setExistentes(data.existentes ?? []);
      if (!data.existentes?.length) {
        if (tipo === 'DNI' && !form.condicion) setForm((prev) => ({ ...prev, condicion: String(opciones.condicion_fiscal_dni) }));
        setPaso('formulario');
      }
    } catch (e) {
      setError(motivo(e, 'No se pudo buscar el documento. Probá de nuevo.'));
    } finally {
      setOcupado(false);
    }
  };

  const cambiarDocumento = () => {
    setPaso('documento');
    setExistentes([]);
    setError(null);
    setAviso(null);
  };

  const validar = () => {
    if (!form.nombre.trim()) return 'El nombre es obligatorio';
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
      } else {
        setError(motivo(e, 'No se pudo crear el cliente. Probá de nuevo.'));
      }
    } finally {
      setOcupado(false);
    }
  };

  const habilitada = opciones?.habilitada === true;
  // A forced own seller without a GBP user cannot create: the backend would answer 409 vendedor_sin_credencial.
  const vendedorSinUsuario =
    opciones?.vendedor_editable === false &&
    !!opciones.vendedor &&
    !opciones.vendedores.some((v) => v.sm_id === opciones.vendedor.sm_id);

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
        confirmDisabled={!habilitada || vendedorSinUsuario}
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
          Cliente creado: <strong>N° {creado.cust_id}</strong> · {creado.nombre}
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
    cuerpo = (
      <div className={styles.form}>
        {!habilitada && (
          <ModalAlert type="warning">La creación de clientes todavía no está habilitada. Podés buscar un documento.</ModalAlert>
        )}
        <div className={styles.documento}>
          <label className={styles.campo}>
            <span className={styles.required}>Tipo de documento</span>
            <select className={styles.select} value={tipo} onChange={(e) => setTipo(e.target.value)} disabled={!enDocumento}>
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
              onChange={(e) => setNumero(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && enDocumento && numero.trim() && buscar()}
              disabled={!enDocumento}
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

        {enDocumento && existentes.length > 0 && (
          <div>
            <p className={styles.nota}>{aviso || 'Ese documento ya tiene cliente. No se puede crear otro.'}</p>
            <Existentes existentes={existentes} onElegido={onElegido} onIrFicha={onClose} />
          </div>
        )}

        {!enDocumento && (
          <>
            <label className={styles.campo}>
              <span className={styles.required}>Nombre</span>
              <input className={styles.input} value={form.nombre} onChange={campo('nombre')} maxLength={100} />
            </label>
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
            {vendedorSinUsuario && (
              <ModalAlert type="warning">
                Tu vendedor no tiene usuario de GBP cargado: pedile a un administrador que lo cargue en Admin → Usuarios
                GBP.
              </ModalAlert>
            )}
            {opciones.vendedor_editable && opciones.vendedores.length === 0 && (
              <p className={styles.nota}>Ningún vendedor tiene usuario de GBP cargado todavía.</p>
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
