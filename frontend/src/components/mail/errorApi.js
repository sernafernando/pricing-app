// The text of an API error as the backend sends it: `{error: {message}}` (HTTPException), a validation list in
// `detail` (422 from pydantic), or a plain `detail`; else the given fallback.
export function errorApi(err, porDefecto) {
  const data = err?.response?.data;
  if (data?.error?.message) return data.error.message;
  const detalle = data?.detail ?? data?.message;
  if (Array.isArray(detalle)) return detalle.map((d) => d.msg).join('. ');
  return typeof detalle === 'string' && detalle ? detalle : porDefecto;
}
