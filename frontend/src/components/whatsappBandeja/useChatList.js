import { useEffect, useRef, useState } from 'react';
import api from '../../services/api';
import { useDebounce } from '../../hooks/useDebounce';
import { useSSEChannel } from '../../hooks/useSSEChannel';
import { LIVE_CHANNEL, TAB_ID, mergePage, mergeRows } from './live';
import { useLiveReader } from './useLiveReader';
import { useLoanEnd } from './lend/useLoanEnd';
import { motivo } from './formato';

const POR_PAGINA = 50;
const MAX_PAGINA = 100; // the most rows the API gives at once
const LIVE_GAP_MS = 2000; // a busy inbox asks for its changed rows at most this often

// The next page after the rows shown; a chat that moved between pages meanwhile is not shown twice.
const agregar = (filas, pagina) => [...filas, ...pagina.filter((c) => !filas.some((f) => f.chat_id === c.chat_id))];

/**
 * The chats the user may read (`GET /whatsapp/chats`), as `ChatLista` shows them, wherever it is shown: the line, the
 * search and the filter, the pages, and the live changes (owner 23/12): an event names the chats with new messages and
 * only those rows are asked for and replaced.
 * `organizacion`: more params of the query (folder, flag); `elegido`: the open chat; a new `refresco` loads it again.
 * Returns `lista` (props of `ChatLista`), `datos` (the answer), `filaViva` (the open chat's row, as the last event left
 * it) and what the open chat tells the list: `cambio(chatId)`, `visto(chatId, hasta)` and `noLeido(chatId)`.
 */
export function useChatList({ filtroInicial = null, organizacion = {}, elegido = null, refresco = 0 } = {}) {
  const [linea, setLinea] = useState(null);
  const [filtro, setFiltro] = useState(filtroInicial);
  const [q, setQ] = useState('');
  const buscado = useDebounce(q.trim(), 300);
  const [datos, setDatos] = useState(null);
  const [lineas, setLineas] = useState([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState(null);
  const [ahora, setAhora] = useState(() => new Date()); // the list's times follow its live changes
  const [filaViva, setFilaViva] = useState(null);
  const consulta = useRef(0); // bumps on every new line / filter / search
  const claveOrganizacion = JSON.stringify(organizacion);

  const parametros = (offset) => {
    const params = { limit: POR_PAGINA, offset, ...organizacion };
    if (linea) params.phone_id = linea;
    if (filtro) params.filtro = filtro;
    if (buscado) params.q = buscado;
    return params;
  };

  // The list, with the unread marks this tab saved while the answer was on its way (it was computed before them).
  const marcas = useRef({ n: 0, porChat: new Map() });
  const llegados = useRef(new Map()); // chat -> the newest message a live event named
  const pedirLista = async (params) => {
    const desde = marcas.current.n;
    const { data } = await api.get('/whatsapp/chats', { params });
    const items = data.items.map((c) => {
      const marca = marcas.current.porChat.get(c.chat_id);
      return marca?.n > desde ? { ...c, ...marca.cambios } : c;
    });
    return { ...data, items };
  };

  useEffect(() => {
    let vigente = true;
    consulta.current += 1;
    setCargando(true);
    setError(null);
    const params = parametros(0);
    pedirLista(params)
      .then((data) => {
        if (!vigente) return;
        setDatos(data);
        setLineas(data.lineas);
        setAhora(new Date());
      })
      .catch((e) => vigente && setError(motivo(e, 'No se pudieron traer los chats.')))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `parametros` reads exactly these
  }, [linea, filtro, buscado, refresco, claveOrganizacion]);

  const mas = () => {
    setCargando(true);
    const params = parametros(datos.items.length);
    const pedido = consulta.current;
    pedirLista(params)
      // A page asked for another line, filter or search arrives late: dropped, never appended to the new list.
      .then((data) => pedido === consulta.current && setDatos((actual) => ({ ...data, items: agregar(actual.items, data.items) })))
      .catch((e) => pedido === consulta.current && setError(motivo(e, 'No se pudieron traer más chats.')))
      .finally(() => pedido === consulta.current && setCargando(false));
  };

  // Live: only the rows an event names (or, after a disconnection, the loaded page again), merged in place: no loading
  // state, and the rows that did not change keep their DOM nodes. A failure is retried by the reader, without a message.
  // It waits for a full load of the list to land: that older answer would undo what an event just brought.
  const leer = async ({ ids, resync }) => {
    const pedido = consulta.current;
    const pedir = (params) =>
      pedirLista({ ...parametros(0), ...params }).then((data) => {
        if (pedido !== consulta.current) return null; // another line, filter or search meanwhile: it asked for its own list
        setLineas(data.lineas);
        setAhora(new Date());
        return data;
      });
    let abierta = null;
    try {
      if (resync) {
        const data = await pedir({ limit: Math.min(MAX_PAGINA, Math.max(POR_PAGINA, datos.items.length)) });
        if (!data) return;
        setDatos((actual) => ({ ...data, items: mergePage(actual.items, data.items, { total: data.total }) }));
        abierta = data.items.find((c) => c.chat_id === elegido);
      }
      if (ids.length) {
        const data = await pedir({ limit: MAX_PAGINA, chat_ids: ids.join(',') });
        if (!data) return;
        setDatos((actual) => ({
          ...data,
          items: mergeRows(actual.items, ids, data.items, { hasMore: actual.items.length < actual.total }),
        }));
        abierta = data.items.find((c) => c.chat_id === elegido) ?? abierta;
      }
      if (!abierta && elegido && (resync || ids.includes(elegido))) {
        // The open chat is not in the filtered list (it was just answered, say): its header still follows it.
        const { data } = await api.get('/whatsapp/chats', { params: { limit: 1, offset: 0, chat_ids: String(elegido) } });
        abierta = data.items.find((c) => c.chat_id === elegido);
      }
      if (abierta) setFilaViva(abierta);
    } catch (e) {
      if (pedido !== consulta.current) return;
      if (e?.response?.status !== 403) throw e; // the reader tries again
      setDatos(null); // no longer the user's to read: nothing else is asked for
      setError(motivo(e, 'No se pudieron traer los chats.'));
    }
  };
  // My own unread count on a chat, changed here at once; my other tabs get it through the live event.
  const sinLeer = (chatId, cambios) => {
    marcas.current.n += 1;
    marcas.current.porChat.set(chatId, { n: marcas.current.n, cambios });
    setDatos((actual) => actual && { ...actual, items: actual.items.map((c) => (c.chat_id === chatId ? { ...c, ...cambios } : c)) });
    setFilaViva((actual) => (actual?.chat_id === chatId ? { ...actual, ...cambios } : actual));
  };

  const vivo = useLiveReader({ read: leer, gapMs: LIVE_GAP_MS, maxIds: MAX_PAGINA, ready: datos != null && !cargando });
  useSSEChannel(
    LIVE_CHANNEL,
    ({ data }) => {
      if (data.origin === TAB_ID) return; // this tab marked it: its row has it already
      if (data.resync) {
        vivo.current.resync();
        return;
      }
      const nuevos = data.chats.filter((c) => c.new); // ticks do not show in the list
      nuevos.forEach((c) => llegados.current.set(c.chat_id, Math.max(llegados.current.get(c.chat_id) ?? 0, ...c.message_ids)));
      vivo.current.changed(nuevos.map((c) => c.chat_id));
    },
    { onOpen: () => vivo.current.resync() },
  );

  // A loan that ends with the list open takes its rows away.
  useLoanEnd((datos?.items ?? []).map((c) => c.prestado_hasta), () => vivo.current.resync());

  return {
    datos,
    filaViva,
    lista: { lineas, linea, onLinea: setLinea, q, onQ: setQ, filtro, onFiltro: setFiltro, datos, cargando, error, onMas: mas, ahora },
    cambio: (chatId) => {
      vivo.current.changed([chatId]); // its own row, wherever it is in the list
      vivo.current.resync(); // and the others: the change may reach other chats of the same customer
    },
    visto: (chatId, hasta) => {
      // Something newer arrived while this was being saved: the server says what is left unread.
      if (llegados.current.get(chatId) > hasta) vivo.current.changed([chatId]);
      else sinLeer(chatId, { unread: 0, marked_unread: false });
    },
    noLeido: (chatId) => sinLeer(chatId, { marked_unread: true }),
  };
}
