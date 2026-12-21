import api from '../../services/api';
import { errorApi } from './errorApi';

// The name in a Content-Disposition: the UTF-8 `filename*` (the real name), else the ASCII `filename`.
function nameFromDisposition(header) {
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(header || '');
  if (utf8) {
    try {
      return decodeURIComponent(utf8[1].trim());
    } catch {
      // malformed escape: fall back to the ASCII name
    }
  }
  return /filename="([^"]*)"/i.exec(header || '')?.[1] || null;
}

// With `responseType: 'blob'` an error body arrives as a Blob too: read the backend's JSON back out of it.
async function reasonFromError(err, fallback) {
  const data = err?.response?.data;
  if (data && typeof data.text === 'function') {
    try {
      return errorApi({ response: { data: JSON.parse(await data.text()) } }, fallback);
    } catch {
      return fallback; // not JSON (a proxy page): the generic message
    }
  }
  return errorApi(err, fallback);
}

/**
 * Saves one attachment of a mail through the authenticated API, always as a download (never shown inline). The name is
 * the server's (it gives unnamed parts one with the extension of their type), else the received one, else the number
 * the reader shows. A failure throws an Error carrying the backend's reason, or `fallback`.
 */
export async function downloadAttachment(mensajeId, adjunto, fallback) {
  let respuesta;
  try {
    respuesta = await api.get(`/mail/mensajes/${mensajeId}/adjuntos/${adjunto.indice}`, { responseType: 'blob' });
  } catch (err) {
    throw new Error(await reasonFromError(err, fallback));
  }
  const url = URL.createObjectURL(respuesta.data);
  const a = document.createElement('a');
  a.href = url;
  a.download =
    nameFromDisposition(respuesta.headers?.['content-disposition']) || adjunto.nombre || `adjunto-${adjunto.indice + 1}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000); // some browsers start the download after click returns
}
