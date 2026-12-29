import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';

export const UNKNOWN = 'No llegó la respuesta y no se sabe si quedó hecho. Fijate cómo está antes de repetirlo.';

/** A POST that may reach Odoo. If the connection is lost, or something in the middle gives up waiting, it may have been
 * done: the error says so, and never that it could not be done. */
export async function postStep(url, body) {
  try {
    return await api.post(url, body);
  } catch (err) {
    const status = err.response?.status;
    if ((status && status < 502) || apiErrorMessage(err)) throw err;
    throw Object.assign(new Error(UNKNOWN), { response: { status, data: { error: { message: UNKNOWN } } } });
  }
}
