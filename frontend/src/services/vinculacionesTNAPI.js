import api from './api';

const BASE = '/tn-vinculaciones';

/** An optional reason as the API takes it: trimmed text, or null when empty. */
const motivoDe = (motivo) => motivo?.trim() || null;

/**
 * "Vinculaciones TN" API (`backend/app/api/endpoints/tn_vinculaciones.py`): one row per Tienda Nube variant with the
 * item it is linked to. Reads need `tn.vinculaciones.ver`; corrections and "Releer GBP" need
 * `tn.vinculaciones.corregir`; the pilot and "Empujar ahora" need `admin.gestionar_tn_publicacion`. Errors carry a
 * Spanish `detail` meant for the user.
 */
export const vinculacionesTNAPI = {
  // Rows per state, rows in the pilot and when GBP was last read.
  resumen: () => api.get(`${BASE}/resumen`),
  // One tab: `{ estado, q, page, page_size }` (page_size up to 200).
  listar: (params) => api.get(BASE, { params }),
  // Up to 20 ERP items by code or description, for "Cambiar a…" / "Vincular a…".
  buscarItems: (q) => api.get(`${BASE}/items`, { params: { q } }),
  historial: (tnVariantId) => api.get(`${BASE}/${tnVariantId}/historial`),
  releerGbp: () => api.post(`${BASE}/releer-gbp`),
  // The reason is optional here only.
  confirmarGbp: (tnVariantId, motivo) => api.post(`${BASE}/${tnVariantId}/confirmar-gbp`, { motivo: motivoDe(motivo) }),
  cambiar: (tnVariantId, itemId, motivo) =>
    api.post(`${BASE}/${tnVariantId}/cambiar`, { item_id: itemId, motivo: motivoDe(motivo) }),
  noVincular: (tnVariantId, motivo) => api.post(`${BASE}/${tnVariantId}/no-vincular`, { motivo: motivoDe(motivo) }),
  marcarDuda: (tnVariantId, motivo) => api.post(`${BASE}/${tnVariantId}/marcar-duda`, { motivo: motivoDe(motivo) }),
  // Every active variant of the TN product to one item.
  vincularProducto: (tnProductId, itemId, motivo) =>
    api.post(`${BASE}/productos/${tnProductId}/vincular`, { item_id: itemId, motivo: motivoDe(motivo) }),
  // TN's live price, promotional price and stock of one variant.
  tnEnVivo: (tnVariantId) => api.get(`${BASE}/${tnVariantId}/tn-en-vivo`),
  // Up to 200 variants in or out of the pilot; `{ actualizadas, rechazadas: [{ tn_variant_id, motivo }] }`.
  piloto: (tnVariantIds, incluir, motivo) =>
    api.post(`${BASE}/piloto`, { tn_variant_ids: tnVariantIds, incluir, motivo: motivoDe(motivo) }),
  // One pilot variant's price and stock to TN now; 409 while the push switch is off.
  empujarAhora: (tnVariantId, motivo) => api.post(`${BASE}/${tnVariantId}/empujar-ahora`, { motivo: motivoDe(motivo) }),
  // Bulk push: the ticked variants (up to 200) or `todos` (every pilot row), one reason;
  // `{ enviadas: [id], fallidas: [{ tn_variant_id, motivo }] }`. 409 while the switch is off or a drain runs.
  empujarVarios: ({ tnVariantIds, todos, motivo }) =>
    api.post(`${BASE}/empujar`, {
      ...(todos ? { todos: true } : { tn_variant_ids: tnVariantIds }),
      motivo: motivoDe(motivo),
    }),
};
