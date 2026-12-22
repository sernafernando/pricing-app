import api from '../../services/api';

const BASE = '/tn-pedidos-gbp';

/**
 * "Envío a GBP" API (`backend/app/api/endpoints/tn_pedidos_gbp.py`, tn-pedidos-gbp): the switch that lets Pricing create
 * the Tienda Nube orders in GBP, its history, the send rows and the backlog comparison. Reading needs
 * `tn.vinculaciones.ver`; changing the switch needs `tienda_nube.enviar_pedidos_gbp`.
 */
export const envioGbpAPI = {
  // `{ config, puede_cambiar, canal_configurado, counts, filas }`.
  estado: () => api.get(BASE),
  // `{ enabled, only_orders, send_from }` -> the saved switch.
  guardar: (datos) => api.put(`${BASE}/config`, datos),
  // Latest changes of the switch: `[{ usuario, cambiado_at, antes, despues }]`.
  cambios: () => api.get(`${BASE}/cambios`),
  // The shadow of every order since 01/10 against what GBP did.
  comparacion: () => api.get(`${BASE}/comparacion-backlog`),
};
