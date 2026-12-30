/** `{problem, message}` when the backend refused because this person has no Odoo key of their own; else null. */
export function sinClaveDe(error) {
  const data = error?.response?.data;
  return data?.codigo === 'sin_clave_odoo' ? { problem: data.problem, message: data.detail } : null;
}
