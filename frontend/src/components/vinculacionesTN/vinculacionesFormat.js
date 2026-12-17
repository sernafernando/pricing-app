/** Labels and formats of the "Vinculaciones TN" window (UI copy in Spanish). */

/** The machine reason of a row's state (`backend/app/services/tn_vinculaciones/estados.py`), as people read it. */
export const MOTIVO_ESTADO = {
  ean_ambiguo: 'El EAN coincide con más de un ítem',
  ean_distinto: 'El EAN corresponde a otro ítem',
  sin_ean: 'Ningún ítem tiene ese EAN',
  sku_distinto: 'Nuestro vínculo por SKU es otro ítem',
  gbp_distinto_de_manual: 'GBP vincula otro ítem que el corregido a mano',
  ultimos_en_cero: 'GBP tiene precio, promo y stock en 0',
  marcado_a_mano: 'Marcado como duda a mano',
};

export const ORIGEN = { gbp: 'GBP', sku: 'SKU', ean: 'EAN', manual: 'Manual' };

export const ESTADO = {
  ok: 'Vinculados OK',
  duda: 'Dudas',
  falla_gbp: 'Fallan en GBP',
  sin_vincular: 'Sin vincular',
  no_vincular: 'No vincular',
};

/** The audit's action types of a variant (`TipoAccion.TN_VINCULO_*`). */
export const TIPO_ACCION = {
  tn_vinculo_confirmado: 'Confirmó GBP',
  tn_vinculo_cambiado: 'Cambió el ítem',
  tn_vinculo_no_vincular: 'Marcó No vincular',
  tn_vinculo_duda: 'Marcó duda',
  tn_vinculo_piloto: 'Piloto',
  tn_vinculo_empujado: 'Empujado a Tienda Nube',
};

export const AVISO_GBP =
  'Corregí también el vínculo en GBP: mientras el módulo de Tienda Nube de GBP esté prendido, sigue usando el suyo.';

/** The API's Spanish `detail`, or `fallback` (a 422's detail is a list, and a network error has none). */
export function mensajeError(err, fallback) {
  const detail = err?.response?.data?.detail;
  return typeof detail === 'string' && detail.trim() ? detail : fallback;
}

export const formatEntero = (n) => (n == null ? '—' : Number(n).toLocaleString('es-AR'));

export function formatPrecio(valor) {
  if (valor == null || valor === '') return '—';
  const n = Number(valor);
  if (Number.isNaN(n)) return String(valor);
  return `$ ${n.toLocaleString('es-AR', { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;
}

export function formatFecha(iso) {
  if (!iso) return '—';
  const fecha = new Date(iso);
  if (Number.isNaN(fecha.getTime())) return String(iso);
  return fecha.toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short' });
}

export const itemTexto = (item) =>
  item ? [item.codigo ?? item.item_id, item.descripcion].filter(Boolean).join(' · ') : '';

/** The quick picks of a row (or a group of rows): EAN candidates, then our SKU link and GBP's item, once each. */
export function candidatosDe(filas) {
  const vistos = new Map();
  for (const fila of filas) {
    for (const item of [...(fila.candidatos_ean ?? []), fila.sku_item, fila.gbp_item]) {
      if (item && !vistos.has(item.item_id)) vistos.set(item.item_id, item);
    }
  }
  return [...vistos.values()];
}

const SI_NO = (valor) => (valor ? 'sí' : 'no');

/** What one audit row changed, in a line: the item, the pilot flag and pushed fields. */
export function cambiosDe({ valores_anteriores: antes, valores_nuevos: despues }) {
  if (!despues) return [];
  const previo = antes ?? {};
  const cambios = [];
  for (const [campo, nuevo] of Object.entries(despues)) {
    const viejo = previo[campo];
    if (viejo === nuevo) continue;
    if (campo === 'item_id') cambios.push(`Ítem ${viejo ?? 'ninguno'} → ${nuevo ?? 'ninguno'}`);
    else if (campo === 'en_piloto') cambios.push(`Piloto: ${SI_NO(viejo)} → ${SI_NO(nuevo)}`);
    else if (campo === 'estado') cambios.push(`Estado: ${ESTADO[viejo] ?? viejo ?? '—'} → ${ESTADO[nuevo] ?? nuevo}`);
    else if (campo === 'origen') cambios.push(`Origen: ${ORIGEN[viejo] ?? viejo ?? '—'} → ${ORIGEN[nuevo] ?? nuevo}`);
    else cambios.push(`${campo}: ${viejo ?? '—'} → ${nuevo ?? '—'}`);
  }
  return cambios;
}
