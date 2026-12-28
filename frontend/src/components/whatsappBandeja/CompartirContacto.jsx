import { useEffect, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import api from '../../services/api';
import ModalTesla from '../ModalTesla';
import { envioIncierto, motivo, nuevoId, telefono } from './formato';
import styles from './WhatsappBandeja.module.css';

const MAX_ELEGIDOS = 20; // the backend's limit
const A_LA_VISTA = 100; // a phone may hold thousands: the search narrows them
const INCIERTO = 'Puede que se haya enviado. Revisá el chat antes de reintentar.';

const llano = (t) => t.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

/** The contacts whose name has every word of `q`, or whose phone has its digits. */
function filtrar(contactos, q) {
  const palabras = llano(q).split(/\s+/).filter(Boolean);
  const digitos = /^[\d\s+()-]+$/.test(q) ? q.replace(/\D/g, '') : '';
  return contactos.filter((c) => {
    const nombre = llano(c.nombre);
    return palabras.every((p) => nombre.includes(p)) || (digitos !== '' && c.telefono.includes(digitos));
  });
}

/**
 * "Compartir contacto" (owner 28/12): the contacts of the phone of the chat's line, asked when it opens and kept
 * nowhere; pick up to 20 and `POST /whatsapp/chats/{id}/contactos` sends them as contact cards in one message.
 * Another seller's customer (`vendedorAjeno`, or the 409) is asked about here before sending. A retry of the same choice
 * reuses its `client_id`; an uncertain send is never offered again. `onEnviado(mensaje | null)`: null = not stored yet.
 */
export default function CompartirContacto({ chatId, citaId, vendedorAjeno, confirmado, onConfirmado, onIncierto, onCerrar, onEnviado }) {
  const [agenda, setAgenda] = useState(null); // {linea, items}
  const [q, setQ] = useState('');
  const [elegidos, setElegidos] = useState(() => new Map());
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  const [incierto, setIncierto] = useState(false);
  const [ajeno, setAjeno] = useState(null); // the other seller's name while asking
  const [intentos, setIntentos] = useState(0);
  const intento = useRef(null);

  useEffect(() => {
    let vigente = true;
    setError(null);
    api
      .get(`/whatsapp/chats/${chatId}/contactos`)
      .then(({ data }) => vigente && setAgenda(data))
      .catch((e) => vigente && setError(motivo(e, 'No se pudieron leer los contactos del celular.')));
    return () => {
      vigente = false;
    };
  }, [chatId, intentos]);

  const n = elegidos.size;
  const encontrados = filtrar(agenda?.items ?? [], q);

  const alternar = (c) => {
    intento.current = null;
    setError(null);
    setElegidos((actual) => {
      const nuevo = new Map(actual);
      if (nuevo.has(c.telefono)) nuevo.delete(c.telefono);
      else if (nuevo.size < MAX_ELEGIDOS) nuevo.set(c.telefono, c);
      return nuevo;
    });
  };

  const enviar = () => {
    if (vendedorAjeno && !ajeno) {
      setAjeno(vendedorAjeno);
      return;
    }
    intento.current ??= nuevoId();
    setEnviando(true);
    setError(null);
    const cuerpo = { telefonos: [...elegidos.keys()], client_id: intento.current };
    if (citaId != null) cuerpo.cita_id = citaId;
    if (ajeno || confirmado) cuerpo.confirmar_cliente_ajeno = true;
    if (ajeno) onConfirmado();
    api
      .post(`/whatsapp/chats/${chatId}/contactos`, cuerpo)
      .then(({ status, data }) => onEnviado(status === 202 ? null : data))
      .catch((e) => {
        setEnviando(false);
        const info = e?.response?.data;
        if (info?.codigo === 'cliente_de_otro_vendedor') {
          setAjeno(info.vendedor || 'otro vendedor');
          return;
        }
        if (envioIncierto(e)) {
          setIncierto(true);
          setError(INCIERTO);
          onIncierto();
          return;
        }
        setError(motivo(e, 'No se pudo enviar el contacto.'));
      });
  };

  const botonEnviar = enviando ? 'Enviando…' : ajeno ? 'Enviar igual' : n > 1 ? `Enviar ${n} contactos` : 'Enviar contacto';

  return (
    <ModalTesla
      isOpen
      onClose={() => !enviando && onCerrar()}
      title="Compartir contacto"
      subtitle={agenda ? `Contactos del celular de ${agenda.linea}` : undefined}
      size="sm"
      closeOnOverlay={!enviando}
      footer={
        <div className="btn-group-tesla right">
          <button type="button" className="btn-tesla ghost" onClick={onCerrar} disabled={enviando}>
            {incierto ? 'Cerrar' : 'Cancelar'}
          </button>
          {!incierto && (
            <button type="button" className="btn-tesla outline-subtle-primary" disabled={n === 0 || enviando} onClick={enviar}>
              {botonEnviar}
            </button>
          )}
        </div>
      }
    >
      <div role="dialog" aria-label="Compartir contacto" className={styles.reenviar}>
        {agenda ? (
          <>
            <label className={styles.reenviarBuscar}>
              <Search size={14} aria-hidden="true" />
              <input
                type="search"
                aria-label="Buscar contacto"
                placeholder="Nombre o número…"
                autoFocus
                value={q}
                onChange={(e) => setQ(e.target.value)}
              />
            </label>
            <ul className={styles.reenviarLista}>
              {encontrados.slice(0, A_LA_VISTA).map((c) => (
                <li key={c.telefono}>
                  <label className={styles.reenviarChat}>
                    <input
                      type="checkbox"
                      checked={elegidos.has(c.telefono)}
                      onChange={() => alternar(c)}
                      disabled={enviando || incierto || (n >= MAX_ELEGIDOS && !elegidos.has(c.telefono))}
                    />
                    <span>{c.nombre}</span>
                    <span className={styles.reenviarLinea}>{telefono(c.telefono)}</span>
                  </label>
                </li>
              ))}
              {encontrados.length === 0 && (
                <li className={styles.vacio}>{agenda.items.length ? 'No hay contactos con esa búsqueda' : 'No hay contactos con teléfono en ese celular'}</li>
              )}
            </ul>
            {encontrados.length > A_LA_VISTA && (
              <p className={styles.reenviarElegidos}>
                Se ven {A_LA_VISTA} de {encontrados.length}. Buscá por nombre o número para encontrar el resto.
              </p>
            )}
            {n > 0 && <p className={styles.reenviarElegidos}>{[...elegidos.values()].map((c) => c.nombre).join(', ')}</p>}
          </>
        ) : (
          !error && <p role="status">Leyendo los contactos del celular…</p>
        )}
        {ajeno && !error && <p role="alert">Este cliente es de {ajeno}. ¿Querés escribirle igual?</p>}
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
        {error && !agenda && (
          <button type="button" className={styles.reintentar} onClick={() => setIntentos((i) => i + 1)}>
            Reintentar
          </button>
        )}
      </div>
    </ModalTesla>
  );
}
