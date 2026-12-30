import { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import VincularWhatsapp from './VincularWhatsapp';
import VendedorLegajo from '../rrhh/VendedorLegajo';
import SinClaveOdoo from '../clientes/SinClaveOdoo';
import { sinClaveDe } from '../clientes/claveOdoo';
import styles from './ClienteContacto.module.css';

const FUENTES = { gbp: 'GBP', manual: 'Manual', whatsapp: 'WhatsApp' };
// The API's error envelope is `{error: {code, message}}` (app/core/exceptions.py).
const motivo = (error) => {
  const data = error?.response?.data;
  return data?.error?.message || data?.detail || 'No se pudo guardar. Probá de nuevo.';
};

function Contactos({ titulo, contactos, editable, onQuitar }) {
  return (
    <div className={styles.grupo}>
      <h5>{titulo}</h5>
      {contactos.length ? (
        <ul aria-label={titulo} className={styles.lista}>
          {contactos.map((c) => (
            <li key={`${c.fuente}-${c.id ?? c.valor}`}>
              <span>{c.valor}</span>
              <span className={styles.fuente}>{FUENTES[c.fuente] ?? c.fuente}</span>
              {editable && c.id != null && (
                <button
                  type="button"
                  className={styles.quitar}
                  aria-label={`Quitar ${c.valor}`}
                  title="Quitar (solo de Pricing)"
                  onClick={() => onQuitar(c)}
                >
                  <X size={14} aria-hidden="true" />
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className={styles.vacio}>—</p>
      )}
    </div>
  );
}

function origenVendedor(v) {
  if (v.fuente === 'gbp') return 'De GBP';
  if (v.fuente === 'pricing') return `Asignado en Pricing · ${v.gbp_nombre ? `en GBP: ${v.gbp_nombre}` : 'sin vendedor en GBP'}`;
  // Nothing in Pricing and GBP's is not a person: a generic one, or none.
  return v.gbp_nombre ? `En GBP: ${v.gbp_nombre} (genérico)` : 'Sin vendedor en GBP';
}

/**
 * The customer's vendedor: Pricing's over GBP's (owner 17/12). `vendedor.asignable` is the backend's answer for this
 * user: `clientes.asignar_vendedor`, or it is their own customer (they hand it to another). Only the permission may
 * remove Pricing's (`puedeQuitar`).
 */
function Vendedor({ cust, vendedor, puedeQuitar, guardar, guardando }) {
  const [opciones, setOpciones] = useState(null);
  const asignable = vendedor.asignable;
  useEffect(() => {
    if (!asignable) return undefined;
    let vigente = true;
    api
      // Exactly who can be assigned (company 1's enabled people, no generic placeholder), by name.
      .get('/clientes/asignacion/vendedores')
      .then(({ data }) => vigente && setOpciones(data))
      .catch(() => vigente && setOpciones([]));
    return () => {
      vigente = false;
    };
  }, [asignable]);

  return (
    <div className={styles.grupo}>
      <h5>Vendedor del cliente</h5>
      <p className={styles.vendedor}>
        {vendedor.nombre ? <VendedorLegajo smId={vendedor.sm_id}>{vendedor.nombre}</VendedorLegajo> : 'Sin asignar'}
      </p>
      <p className={styles.origen}>{origenVendedor(vendedor)}</p>
      {asignable && (
        <select
          aria-label="Vendedor del cliente"
          className={styles.control}
          value={vendedor.sm_id ?? ''}
          disabled={!opciones || guardando}
          onChange={(e) => guardar(() => api.put(`/clientes/${cust}/vendedor`, { sm_id: e.target.value ? Number(e.target.value) : null }))}
        >
          {(puedeQuitar || vendedor.sm_id == null) && <option value="">Sin asignar</option>}
          {(opciones ?? []).map((v) => (
            <option key={v.sm_id} value={v.sm_id}>
              {v.nombre}
            </option>
          ))}
          {/* The current one when it is no longer assignable (e.g. disabled): shown, so the selector tells the truth. */}
          {opciones && vendedor.sm_id && !opciones.some((v) => v.sm_id === vendedor.sm_id) && (
            <option value={vendedor.sm_id}>{`${vendedor.nombre ?? `Vendedor ${vendedor.sm_id}`} (no disponible)`}</option>
          )}
        </select>
      )}
    </div>
  );
}

/**
 * A customer's phones, emails and vendedor in the Clientes detail (vpf-vendedores-multi PR3). GBP's values come first
 * and win; ours (typed here or from a WhatsApp chat) are kept in Pricing, never in GBP, and listed after them with
 * their source. Adding/removing ours needs `clientes.editar_contacto`; the vendedor in Pricing (over GBP's) is changed
 * with `clientes.asignar_vendedor`, or by the customer's own vendedor. With `whatsapp.vincular`, a WhatsApp chat number
 * is linked from here too (linker A). Each write answers the customer's effective data, handed to `onChange`.
 */
export default function ClienteContacto({ row, onChange }) {
  const { tienePermiso } = usePermisos();
  const [tipo, setTipo] = useState('telefono');
  const [valor, setValor] = useState('');
  const [error, setError] = useState(null);
  const [clave, setClave] = useState(null); // refused: no Odoo key of their own
  const [guardando, setGuardando] = useState(false);

  if (!row.vendedor_cliente || !row.codigo) {
    return <p className={styles.vacio}>Sin datos de GBP para este cliente</p>;
  }
  const cust = row.codigo.trim();
  const puedeEditar = tienePermiso('clientes.editar_contacto');

  const guardar = async (pedido) => {
    setGuardando(true);
    setError(null);
    setClave(null);
    try {
      const { data } = await pedido();
      onChange(data);
      return true;
    } catch (e) {
      const falta = sinClaveDe(e);
      if (falta) setClave(falta);
      else setError(motivo(e));
      return false;
    } finally {
      setGuardando(false);
    }
  };
  const agregar = async (event) => {
    event.preventDefault();
    if (await guardar(() => api.post(`/clientes/${cust}/contactos`, { tipo, valor: valor.trim() }))) setValor('');
  };
  const quitar = (c) => guardar(() => api.delete(`/clientes/${cust}/contactos/${c.id}`));

  return (
    <div className={styles.contacto}>
      <div className={styles.grupos}>
        <Contactos titulo="Teléfonos" contactos={row.telefonos ?? []} editable={puedeEditar} onQuitar={quitar} />
        <Contactos titulo="Emails" contactos={row.emails ?? []} editable={puedeEditar} onQuitar={quitar} />
        <Vendedor cust={cust} vendedor={row.vendedor_cliente} puedeQuitar={tienePermiso('clientes.asignar_vendedor')} guardar={guardar} guardando={guardando} />
      </div>
      {puedeEditar && (
        <form className={styles.agregar} onSubmit={agregar}>
          <select aria-label="Tipo de contacto" className={styles.control} value={tipo} onChange={(e) => setTipo(e.target.value)}>
            <option value="telefono">Teléfono</option>
            <option value="email">Email</option>
          </select>
          <input
            aria-label="Nuevo contacto"
            className={styles.control}
            type={tipo === 'email' ? 'email' : 'tel'}
            placeholder={tipo === 'email' ? 'nombre@empresa.com' : '11 2345-6789'}
            value={valor}
            maxLength={200}
            onChange={(e) => setValor(e.target.value)}
          />
          <button type="submit" className="btn-tesla outline-subtle-primary sm" disabled={guardando || !valor.trim()}>
            Agregar
          </button>
          <span className={styles.nota}>Se guarda en Pricing, no en GBP.</span>
        </form>
      )}
      {clave && <SinClaveOdoo clave={clave} />}
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      {tienePermiso('whatsapp.vincular') && <VincularWhatsapp cust={cust} onChange={onChange} />}
    </div>
  );
}

/**
 * The customer card's vendedor (Clientes → Ver ficha): the same selector, on its own. `onChange` gets the new
 * vendedor the backend answers.
 */
export function VendedorDelCliente({ custId, vendedor, onChange }) {
  const { tienePermiso } = usePermisos();
  const [error, setError] = useState(null);
  const [guardando, setGuardando] = useState(false);
  const guardar = async (pedido) => {
    setGuardando(true);
    setError(null);
    try {
      const { data } = await pedido();
      onChange(data.vendedor);
    } catch (e) {
      setError(motivo(e));
    } finally {
      setGuardando(false);
    }
  };
  return (
    <div className={styles.contacto}>
      <Vendedor cust={String(custId)} vendedor={vendedor} puedeQuitar={tienePermiso('clientes.asignar_vendedor')} guardar={guardar} guardando={guardando} />
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </div>
  );
}
