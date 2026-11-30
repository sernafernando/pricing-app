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

/** What stops an upload before it is sent, or null: too many files, a non image/PDF one or one too heavy. */
export function problemaDeDocumentos(archivos) {
  if (archivos.length > MAX_DOCUMENTOS) return `Se suben hasta ${MAX_DOCUMENTOS} archivos a la vez.`;
  for (const archivo of archivos) {
    if (!EXTENSIONES.has(extensionDe(archivo.name))) return `«${archivo.name}» no es una imagen (JPG, PNG, WebP) ni un PDF.`;
    if (archivo.size > MAX_MB * 1024 * 1024) return `«${archivo.name}» pesa más de ${MAX_MB} MB.`;
  }
  return null;
}

const NUMERO = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 1 });

/** `820 B`, `14,2 KB`, `1,3 MB`. */
export function formatTamano(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${NUMERO.format(bytes / 1024)} KB`;
  return `${NUMERO.format(bytes / (1024 * 1024))} MB`;
}
