import api from '../../services/api';

const URL = '/cancelled-in-transit';
const post = (path, data = {}) => api.post(`${URL}${path}`, data).then((r) => r.data);
const of = (id) => `/${encodeURIComponent(id)}`;

export const readBoard = (params) => api.get(URL, { params }).then((r) => r.data);
export const scan = (code, current) => post('/scan', { code, current });
/** The same code, which was of another box: `unitId` is what it had written on the first one. */
export const scanAnotherBox = (code, unitId) => post('/scan', { code, of_another_box: unitId });
export const markReturned = (id, data = {}) => post(`${of(id)}/return`, data);
export const undo = (id, kind) => post(`${of(id)}/undo`, { kind });
export const markLost = (ids, note) => post('/lost', { shipping_ids: ids, note });
export const charge = (ids, kind, on) => post('/charge', { shipping_ids: ids, kind, on });
export const addLoose = (code, note) => post('/loose', { code, note });
export const assignLoose = (markId, id) => post(`/loose/${markId}/assign`, { shipping_id: id });
export const undoLoose = (markId) => post(`/loose/${markId}/undo`);
