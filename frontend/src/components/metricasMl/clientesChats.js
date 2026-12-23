import api from '../../services/api';

const CHATS_URL = '/whatsapp/chats/de-clientes';
// The most customers one request takes (`MAX_CLIENTES_CHATS` in schemas/whatsapp_bandeja.py).
const CHATS_LOTE = 5000;

/**
 * Each customer's newest readable WhatsApp chat, `{cust_id: chat_id}`, for the Clientes ranking's WhatsApp links
 * (metricas-fuera-ranking-clientes L2): the customers asked `lote` at a time (a long period can have more than one
 * request takes) and the answers merged. Rejects when any batch fails.
 */
export async function pedirChats(custIds, lote = CHATS_LOTE) {
  const lotes = [];
  for (let i = 0; i < custIds.length; i += lote) lotes.push(custIds.slice(i, i + lote));
  const respuestas = await Promise.all(lotes.map((ids) => api.post(CHATS_URL, { cust_ids: ids })));
  return Object.assign({}, ...respuestas.map(({ data }) => data.chats ?? {}));
}
