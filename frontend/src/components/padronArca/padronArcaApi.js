import api from '../../services/api';

const BASE = '/administracion/padron-arca';

/**
 * "Padrón ARCA" API (`backend/app/routers/administracion_padron_arca.py`, padron-propio-arca). Reading needs
 * `administracion.ver_proveedores`; changing anything needs `administracion.gestionar_padron`.
 */
export const padronArcaAPI = {
  // `{ config, can_manage, can_see_customers, counts, open_reviews }`.
  estado: () => api.get(BASE),
  // `{ enabled, ttl_days, active_days }` -> the saved config.
  guardar: (config) => api.put(`${BASE}/config`, config),
  // `{ total, page, page_size, items }`.
  revisiones: (params) => api.get(`${BASE}/revisiones`, { params }),
  // `open` | `reviewed`. The IVA condition never changes.
  marcar: (id, status) => api.put(`${BASE}/revisiones/${id}`, { status }),
};
