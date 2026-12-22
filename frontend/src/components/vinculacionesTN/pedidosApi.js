import api from '../../services/api';

const BASE = '/tn-vinculaciones/pedidos';

/**
 * "Pedidos" tab API (`backend/app/api/endpoints/tn_vinculaciones.py`, tn-pedidos-sombra S6): the shadow of the GBP orders
 * Pricing would send for each Tienda Nube order, compared with the ones GBP's own module created. Read-only; needs
 * `tn.vinculaciones.ver`. Nothing here sends anything to GBP or Tienda Nube.
 */
export const pedidosAPI = {
  // `{ counts: { diff, match, review, gbp_missing, pending }, by_area: { 10, 20 }, st_id_by_payment_kind: [...] }`.
  resumen: () => api.get(`${BASE}/resumen`),
  // `{ status, area, page, page_size }` -> `{ rows, total, page, page_size }`; `status` is a comparison status or `review`.
  listar: (params) => api.get(BASE, { params }),
  // One order: the payload we would send and the field-by-field comparison.
  detalle: (tnOrderId) => api.get(`${BASE}/${tnOrderId}`),
};
