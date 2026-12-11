/**
 * The API names only the people outside Pricing; a Pricing user comes as `{ usuario_id, nombre: null }`. The screen
 * fills the name in from the people it knows: the signed-in user and `/odoo/calendario/personas`.
 */
function nombreDe(persona, conocidos) {
  if (!persona || persona.nombre || persona.usuario_id == null) return persona;
  const nombre = conocidos.get(persona.usuario_id);
  return nombre ? { ...persona, nombre } : persona;
}

export function conNombres(evento, personas, yo) {
  if (!evento) return evento;
  const conocidos = new Map(personas.map((p) => [p.usuario_id, p.nombre]));
  if (yo?.id != null && yo.nombre) conocidos.set(yo.id, yo.nombre);
  return {
    ...evento,
    organizador: nombreDe(evento.organizador, conocidos),
    invitados: (evento.invitados ?? []).map((i) => nombreDe(i, conocidos)),
  };
}
