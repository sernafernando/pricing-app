/**
 * The reason of a failed Odoo call for the user (study §8.1: `{detail}` with Odoo's or Pricing's message; the
 * standard `{error: {message}}` envelope; FastAPI's 422 list), else `porDefecto`.
 */
export function motivo(error, porDefecto) {
  const data = error?.response?.data;
  if (typeof data?.error?.message === 'string' && data.error.message) return data.error.message;
  const detail = data?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail)) {
    const mensajes = detail.map((d) => d?.msg).filter((m) => typeof m === 'string' && m);
    if (mensajes.length) return mensajes.map((m) => m.replace(/^Value error, /, '')).join('. ');
  }
  return porDefecto;
}
