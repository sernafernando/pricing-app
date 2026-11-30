import { apiErrorMessage } from '../../utils/apiErrorMessage';

/**
 * The documents of a tactical's collection (L46): what the file picker offers and the quick checks before an upload.
 * The server checks again by content (the picker's filter and the extension are only a hint).
 */

export const MAX_DOCUMENTOS = 10;
export const MAX_MB = 10;
const EXTENSIONES = new Set(['pdf', 'jpg', 'jpeg', 'png', 'webp']);

export const ACEPTA_DOCUMENTOS = 'application/pdf,image/jpeg,image/png,image/webp,.pdf,.jpg,.jpeg,.png,.webp';

const extensionDe = (nombre) => {
  const punto = nombre.lastIndexOf('.');
  return punto < 0 ? '' : nombre.slice(punto + 1).toLowerCase();
};

/** What stops one file before it is sent, or null: not an image or a PDF, or over 10 MB. */
export function problemaDeArchivo(archivo) {
  if (!EXTENSIONES.has(extensionDe(archivo.name))) return `«${archivo.name}» no es una imagen (JPG, PNG, WebP) ni un PDF.`;
  if (archivo.size > MAX_MB * 1024 * 1024) return `«${archivo.name}» pesa más de ${MAX_MB} MB.`;
  return null;
}

/**
 * The message for a file the server did not take: a 413 (the proxy refused the request for its size, before the app
 * saw it) says so; otherwise the server's own message (it names the file), else a generic one naming it.
 */
export function mensajeDeSubida(err, nombre) {
  if (err?.response?.status === 413) return `«${nombre}» es demasiado grande para subirlo (máximo ${MAX_MB} MB).`;
  return apiErrorMessage(err, `No se pudo subir «${nombre}».`);
}

const NUMERO = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 1 });

/** `820 B`, `14,2 KB`, `1,3 MB`. */
export function formatTamano(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${NUMERO.format(bytes / 1024)} KB`;
  return `${NUMERO.format(bytes / (1024 * 1024))} MB`;
}
