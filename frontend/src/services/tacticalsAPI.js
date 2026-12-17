import api from './api';
import { sellInAPI } from './sellInAPI';

const TACTICALS = '/tacticals';

/**
 * Tacticals (`/api/tacticals`, handoffs/tactical-tarea.md, "Contrato final"): a brand program whose lines live in the
 * sell-in and sell-out engines.
 * - `listar(params)`: takes tipo, marca, moneda (`ARS` | `USD`), estado (`vigentes` | `vencidos` | `anulados` | `pendientes_aprobacion`), desde,
 *   hasta, q, page and page_size, and answers `{ items, total }`, each tactical with its lines and their usage.
 * - `listar` also answers `pendientes_aprobacion`: how many loads wait for approval (the pending tacticals the other
 *   filters match plus the standalone pending loads); its `kpis` leave pending tacticals out.
 * - `aprobarOffset(id)`: `POST /offsets-ganancia/{id}/aprobar` (tacticals approval S10), a legacy profit offset of the
 *   inbox, which has no record panel to approve it from.
 * - `cargasPendientes(params)`: `GET /tacticals/cargas-pendientes` (`tipo` optional; `page`, `page_size` up to 200),
 *   one page of the bonuses, purchases, campaigns and profit offsets loaded on their own that wait for approval:
 *   `{ items: [{ origen, id, nombre, marca, moneda, fecha_desde, fecha_hasta, usuario_id, usuario_nombre,
 *   created_at }], total, page, page_size }`, newest first.
 * - `detalle(id)`: `GET /tacticals/{id}`, one tactical with its lines (Renovar prefills Nuevo tactical from it).
 * - `crear(body)`: `POST /tacticals`, a header with its lines at once, all or nothing; a 422 `{error: {message}}`
 *   names the line ("Línea 3: …").
 * - `editar(id, body)`: `PATCH /tacticals/{id}`, only nombre, nota, fecha_hasta and each line's caps
 *   (`lineas: [{linea, tope_unidades?, tope_monto?}]`, a null cap removes it); a 422 names the line.
 * - `reemplazar(id, body)`: `PUT /tacticals/{id}`, the create's body: the whole definition is loaded again under the
 *   same id and what it applied is recomputed (S8); a 409 when it is voided or collected, a 422 names the line.
 * - `anular(id, motivo)`: `POST /tacticals/{id}/anular`, voids the tactical and every child (the reason, or null,
 *   goes to the audit rows); a 409 when it is already voided.
 * - `cobrar(id, body)`: `PUT /tacticals/{id}/cobranza`, saves its one collection record (`fecha_cobro` required; medio
 *   nota_credito | fondo_distribuidor | otro with nc_numero / distribuidor / otro_detalle; observaciones): "Cobrado".
 * - `deshacerCobro(id)`: `DELETE /tacticals/{id}/cobranza`, back to "Pendiente" (a 204 when there was none).
 * - Collection documents (L46), images or PDFs on every medium, all with `<tipo>.gestionar`: `adjuntos(id)` lists them
 *   (`[{ id, nombre_archivo, mime_type, tamano_bytes, subido_por_id, created_at }]`), `subirAdjuntos(id, files)` posts
 *   up to 10 as multipart `archivos` (all or nothing: a 422 names the refused file), `abrirAdjunto(id, adjuntoId,
 *   descargar)` answers the file as a Blob (inline or as a download) and `eliminarAdjunto(id, adjuntoId)` deletes one.
 * - `listar` also takes `cobranza` (`cobrados` | `pendientes`) and answers `kpis` (Pendientes / Cobrados over the
 *   other filters: `{ cantidad, montos: [{ moneda, monto }] }`).
 * - `buscarProductos(q)`: the catalog search Offset uses (`GET /buscar-productos-catalogo`, 2+ characters).
 * - `buscarFacturas(q)`: the Compras operations Sell in links (`GET /sell-in/compras/operaciones`, newest first).
 */
export const tacticalsAPI = {
  listar: (params) => api.get(TACTICALS, { params }),
  cargasPendientes: (params) => api.get(`${TACTICALS}/cargas-pendientes`, { params }),
  aprobarOffset: (id) => api.post(`/offsets-ganancia/${id}/aprobar`),
  detalle: (id) => api.get(`${TACTICALS}/${id}`),
  crear: (body) => api.post(TACTICALS, body),
  editar: (id, body) => api.patch(`${TACTICALS}/${id}`, body),
  reemplazar: (id, body) => api.put(`${TACTICALS}/${id}`, body),
  anular: (id, motivo) => api.post(`${TACTICALS}/${id}/anular`, { motivo }),
  // A pending tactical starts applying with all its lines; needs `tacticals.aprobar` (409 when not pending).
  aprobar: (id) => api.post(`${TACTICALS}/${id}/aprobar`),
  cobrar: (id, body) => api.put(`${TACTICALS}/${id}/cobranza`, body),
  deshacerCobro: (id) => api.delete(`${TACTICALS}/${id}/cobranza`),
  // Check / uncheck the payment as verified (siso-pago-verificado S1); needs `tacticals.verificar_pagos`.
  verificarCobro: (id, verificado) => api.put(`${TACTICALS}/${id}/cobranza/verificacion`, { verificado }),
  adjuntos: (id) => api.get(`${TACTICALS}/${id}/cobranza/adjuntos`),
  subirAdjuntos: (id, files) => {
    const form = new FormData();
    files.forEach((file) => form.append('archivos', file));
    return api.post(`${TACTICALS}/${id}/cobranza/adjuntos`, form, { headers: { 'Content-Type': 'multipart/form-data' } });
  },
  abrirAdjunto: (id, adjuntoId, descargar = false) =>
    api.get(`${TACTICALS}/${id}/cobranza/adjuntos/${adjuntoId}`, { params: { descargar }, responseType: 'blob' }),
  eliminarAdjunto: (id, adjuntoId) => api.delete(`${TACTICALS}/${id}/cobranza/adjuntos/${adjuntoId}`),
  buscarProductos: (q) => api.get('/buscar-productos-catalogo', { params: { q } }).then((r) => r.data ?? []),
  buscarFacturas: (q) => sellInAPI.operaciones(q ? { q } : {}).then((r) => r.data?.items ?? []),
};
