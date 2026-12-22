import { useEffect, useRef, useState } from 'react';
import { Check, Search } from 'lucide-react';
import api from '../../services/api';
import { useDebounce } from '../../hooks/useDebounce';
import ModalTesla from '../ModalTesla';
import { motivo, nombreMedia, telefono, titulo } from './formato';
import styles from './WhatsappBandeja.module.css';

const MAX_CHATS = 20;

function nuevoId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

const ESTADO = {
  enviado: 'Enviado',
  aceptado: 'Enviado. Aparece en el chat en unos minutos.',
  incierto: 'Puede que se haya enviado. Revisá el chat antes de reintentar.',
};

/**
 * "Reenviar" a message (owner 22/12: "no se puede reenviar msj"): search the inbox's chats, pick up to 20, and
 * `POST /whatsapp/mensajes/{id}/reenviar` sends it to each from its own line (media re-sent from Pricing's copy).
 * One result per chat; another seller's customer gets "Enviar igual", which resends only that chat with the same
 * `client_id` and its confirmation. `onCerrar(huboEnvios)`.
 */
export default function Reenviar({ mensaje, onCerrar }) {
  const [q, setQ] = useState('');
  const [chats, setChats] = useState([]);
  const [elegidos, setElegidos] = useState(() => new Map());
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);
  const [resultados, setResultados] = useState(null); // Map chat_id -> resultado
  const clientId = useRef(nuevoId());
  const buscado = useDebounce(q, 300);

  useEffect(() => {
    let vigente = true;
    api
      .get('/whatsapp/chats', { params: { q: buscado.trim() || undefined, limit: 20 } })
      .then(({ data }) => vigente && setChats(data.items))
      .catch((e) => vigente && setError(motivo(e, 'No se pudieron buscar los chats.')));
    return () => {
      vigente = false;
    };
  }, [buscado]);

  const alternar = (chat) =>
    setElegidos((actual) => {
      const nuevo = new Map(actual);
      if (nuevo.has(chat.chat_id)) nuevo.delete(chat.chat_id);
      else if (nuevo.size < MAX_CHATS) nuevo.set(chat.chat_id, chat);
      return nuevo;
    });

  const enviar = (chatIds, confirmar = []) => {
    setEnviando(true);
    setError(null);
    return api
      .post(`/whatsapp/mensajes/${mensaje.id}/reenviar`, {
        chat_ids: chatIds,
        client_id: clientId.current,
        confirmar_cliente_ajeno: confirmar,
      })
      .then(({ data }) =>
        setResultados((actual) => {
          const nuevo = new Map(actual || []);
          data.resultados.forEach((r) => nuevo.set(r.chat_id, r));
          return nuevo;
        }),
      )
      .catch((e) => setError(motivo(e, 'No se pudo reenviar el mensaje.')))
      .finally(() => setEnviando(false));
  };

  const huboEnvios = resultados != null && [...resultados.values()].some((r) => r.estado !== 'error');
  const n = elegidos.size;
  const vista = mensaje.texto || (mensaje.tiene_media ? nombreMedia(mensaje.tipo, mensaje.media_tipo) : '');

  return (
    <ModalTesla isOpen onClose={() => onCerrar(huboEnvios)} title="Reenviar mensaje" size="sm" closeOnOverlay={!enviando}>
      <div role="dialog" aria-label="Reenviar mensaje" className={styles.reenviar}>
        <p className={styles.reenviarVista}>{vista}</p>
        {resultados == null ? (
          <>
            <label className={styles.reenviarBuscar}>
              <Search size={14} aria-hidden="true" />
              <input type="search" aria-label="Buscar chat" placeholder="Buscar chat…" value={q} onChange={(e) => setQ(e.target.value)} />
            </label>
            <ul className={styles.reenviarLista}>
              {chats.map((c) => (
                <li key={c.chat_id}>
                  <label className={styles.reenviarChat}>
                    <input type="checkbox" checked={elegidos.has(c.chat_id)} onChange={() => alternar(c)} disabled={enviando} />
                    <span>{titulo(c)}</span>
                    <span className={styles.reenviarLinea}>
                      {telefono(c.telefono)} · {c.linea}
                    </span>
                  </label>
                </li>
              ))}
              {chats.length === 0 && <li className={styles.vacio}>No hay chats con esa búsqueda</li>}
            </ul>
            {n > 0 && (
              <p className={styles.reenviarElegidos}>
                {[...elegidos.values()].map(titulo).join(', ')}
              </p>
            )}
          </>
        ) : (
          <ul className={styles.reenviarLista}>
            {[...resultados.values()].map((r) => {
              const c = elegidos.get(r.chat_id);
              return (
                <li key={r.chat_id} className={styles.reenviarResultado}>
                  <span>{c ? titulo(c) : `Chat ${r.chat_id}`}</span>
                  {r.estado === 'enviado' ? (
                    <span className={styles.reenviarOk}>
                      <Check size={14} aria-hidden="true" /> {ESTADO.enviado}
                    </span>
                  ) : (
                    <span>{ESTADO[r.estado] || r.detail || 'No se envió.'}</span>
                  )}
                  {r.codigo === 'cliente_de_otro_vendedor' && (
                    <button type="button" className="btn-tesla ghost" disabled={enviando} onClick={() => enviar([r.chat_id], [r.chat_id])}>
                      Enviar igual
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {error && (
          <p className={styles.error} role="alert">
            {error}
          </p>
        )}
        <div className="btn-group-tesla right">
          <button type="button" className="btn-tesla ghost" onClick={() => onCerrar(huboEnvios)} disabled={enviando}>
            {resultados == null ? 'Cancelar' : 'Cerrar'}
          </button>
          {resultados == null && (
            <button
              type="button"
              className="btn-tesla outline-subtle-primary"
              disabled={n === 0 || enviando}
              onClick={() => enviar([...elegidos.keys()])}
            >
              {enviando ? 'Reenviando…' : `Reenviar a ${n} ${n === 1 ? 'chat' : 'chats'}`}
            </button>
          )}
        </div>
      </div>
    </ModalTesla>
  );
}
