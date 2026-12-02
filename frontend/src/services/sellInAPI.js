import api from './api';

const BASE = '/sell-in/compras';

/**
 * Sell-in purchases API (`backend/app/routers/sell_in_compras.py`). Reads need
 * `sell_in.ver`; the operation search and void need `sell_in.gestionar`. Creating is `POST /tacticals` (tacticalsAPI).
 */
export const sellInAPI = {
  listar: (params) => api.get(BASE, { params }),
  // Same filters as `listar`; `conteo` ignores `aplica` so the chips keep all three counts.
  resumen: (params) => api.get(`${BASE}/resumen`, { params }),
  detalle: (id) => api.get(`${BASE}/${id}`),
  // The operation picker: `q`, optional `proveedor_id`/`moneda`, and `excluir` (ids already linked).
  operaciones: (params) => api.get(`${BASE}/operaciones`, { params, paramsSerializer: { indexes: null } }),
  // One operation's products (ordered and received units), for the picker's hover card; needs `sell_in.gestionar`.
  operacionProductos: (id) => api.get(`${BASE}/operaciones/${id}/productos`),
  // One operation's invoiced lines for an invoice line's items grid (`sell_in.ver`): `facturas` the picked CT ids,
  // `bono_id` the line's bonus, to flag its "Ítem nuevo sin cargar"; OC lines while nothing is invoiced.
  facturado: (id, { facturas, bonoId } = {}) =>
    api.get(`${BASE}/operaciones/${id}/facturado`, {
      params: { ...(facturas?.length ? { facturas } : {}), ...(bonoId ? { bono_id: bonoId } : {}) },
      paramsSerializer: { indexes: null },
    }),
  anular: (id, motivo) => api.post(`${BASE}/${id}/anular`, { motivo: motivo?.trim() || null }),
  // A pending purchase loaded on its own starts applying (`tacticals.aprobar`); a tactical's is approved with it.
  aprobar: (id) => api.post(`${BASE}/${id}/aprobar`),
  // All or nothing; a refused set (409, or 422 for unknown ids) names each one (`{ mensaje, rechazadas: [{ id, motivo }] }`).
  anularMasivo: (ids, motivo) => api.post(`${BASE}/anular-masivo`, { ids, motivo: motivo?.trim() || null }),
  // The supplier picker (`GET /administracion/proveedores`, active ones by default).
  proveedores: (search) => api.get('/administracion/proveedores', { params: { search, page_size: 10 } }),
};

const BONOS = '/sell-in/bonos';

/**
 * Brand bonuses API (`backend/app/routers/sell_in_bonos.py`): an amount per invoiced unit of a brand over a
 * supplier-invoice date range, applied by the worker. Reads need `sell_in.ver`; create, edit and void need
 * `sell_in.gestionar`. Edit is a full replace.
 */
export const sellInBonosAPI = {
  listar: (params) => api.get(BONOS, { params }),
  detalle: (id) => api.get(`${BONOS}/${id}`),
  // Generated purchases, brand operations pending an invoice and out of range, each capped with its count.
  alcance: (id) => api.get(`${BONOS}/${id}/alcance`),
  crear: (body) => api.post(BONOS, body),
  editar: (id, body) => api.put(`${BONOS}/${id}`, body),
  anular: (id, motivo) => api.post(`${BONOS}/${id}/anular`, { motivo: motivo?.trim() || null }),
  // A pending bonus loaded on its own starts applying (`tacticals.aprobar`); a tactical's is approved with it.
  aprobar: (id) => api.post(`${BONOS}/${id}/aprobar`),
  anularMasivo: (ids, motivo) => api.post(`${BONOS}/anular-masivo`, { ids, motivo: motivo?.trim() || null }),
};

const SOSPECHOSAS = '/costo-si/sospechosas';

/**
 * Purchases held out of costo SI for a suspicious price (`backend/app/routers/costo_si.py`, owner L29): a price below
 * 1/10 or above 10x the costo SI right before the invoice. Reading needs `sell_in.ver`; a decision also needs
 * `costo_si.revisar` and sends the price the reviewer saw (409: the invoice was corrected since, read the list again).
 */
export const costoSiSospechasAPI = {
  listar: (params) => api.get(SOSPECHOSAS, { params }),
  resumen: () => api.get(`${SOSPECHOSAS}/resumen`),
  aceptar: (id, precio, nota) => api.post(`${SOSPECHOSAS}/${id}/aceptar`, { precio, nota: nota?.trim() || null }),
  excluir: (id, precio, nota) => api.post(`${SOSPECHOSAS}/${id}/excluir`, { precio, nota: nota?.trim() || null }),
};
