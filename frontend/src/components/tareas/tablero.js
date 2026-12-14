/**
 * Pure helpers of the Tareas board (study §8.4). A card's place is its column (`etapa_id`) and its `orden` in it;
 * a move is saved as the target column plus the card it lands after (`despues_de_id`, null = first).
 */

const TZ = 'America/Argentina/Buenos_Aires';

export const idTarjeta = (id) => `tarea-${id}`;
export const idColumna = (id) => `etapa-${id}`;

const numero = (id, prefijo) => {
  if (typeof id !== 'string' || !id.startsWith(prefijo)) return null;
  const n = Number(id.slice(prefijo.length));
  return Number.isInteger(n) ? n : null;
};

/** The tasks of one column, in board order. */
export function enColumna(tareas, etapaId) {
  return tareas.filter((t) => t.etapa_id === etapaId).sort((a, b) => a.orden - b.orden || a.id - b.id);
}

/**
 * Where a drop of `activeId` on `overId` (a card or a column) lands: `{tareaId, etapaId, despuesDeId}`, or null when
 * it lands nowhere or changes nothing. On a column: last in it. On a card of another column: before that card. Within
 * the card's own column: after the card when moving down, before it when moving up (dnd-kit's sortable feel).
 */
export function destinoDeArrastre(tareas, activeId, overId) {
  const tareaId = numero(activeId, 'tarea-');
  const tarea = tareas.find((t) => t.id === tareaId);
  if (!tarea || overId == null) return null;
  const original = enColumna(tareas, tarea.etapa_id).map((t) => t.id);

  let etapaId;
  let despuesDeId;
  const sobreColumna = numero(overId, 'etapa-');
  if (sobreColumna != null) {
    etapaId = sobreColumna;
    const resto = enColumna(tareas, etapaId).filter((t) => t.id !== tareaId);
    despuesDeId = resto.length ? resto[resto.length - 1].id : null;
  } else {
    const sobre = tareas.find((t) => t.id === numero(overId, 'tarea-'));
    if (!sobre || sobre.id === tareaId) return null;
    etapaId = sobre.etapa_id;
    const resto = enColumna(tareas, etapaId).filter((t) => t.id !== tareaId);
    const i = resto.findIndex((t) => t.id === sobre.id);
    const bajando = etapaId === tarea.etapa_id && original.indexOf(tareaId) < original.indexOf(sobre.id);
    despuesDeId = bajando ? sobre.id : i > 0 ? resto[i - 1].id : null;
  }

  if (etapaId === tarea.etapa_id) {
    const resto = original.filter((id) => id !== tareaId);
    const antes = resto.indexOf(despuesDeId) + 1; // -1 + 1 = 0 when it goes first
    const nueva = [...resto.slice(0, antes), tareaId, ...resto.slice(antes)];
    if (nueva.every((id, i) => id === original[i])) return null;
  }
  return { tareaId, etapaId, despuesDeId };
}

/** The board after a move, as the server will order it: the card placed after `despuesDeId`, its column renumbered. */
export function aplicarMovimiento(tareas, { tareaId, etapaId, despuesDeId }) {
  const movida = tareas.find((t) => t.id === tareaId);
  if (!movida) return tareas;
  const resto = enColumna(tareas, etapaId).filter((t) => t.id !== tareaId);
  const antes = resto.findIndex((t) => t.id === despuesDeId) + 1;
  const columna = [...resto.slice(0, antes), { ...movida, etapa_id: etapaId }, ...resto.slice(antes)];
  const orden = new Map(columna.map((t, i) => [t.id, i + 1]));
  return tareas.map((t) =>
    t.id === tareaId ? { ...movida, etapa_id: etapaId, orden: orden.get(t.id) } : orden.has(t.id) ? { ...t, orden: orden.get(t.id) } : t,
  );
}

/** A deadline (ISO with offset) as the `YYYY-MM-DD` of its day in Buenos Aires, for a date input; '' when none. */
export function venceAInput(vence) {
  if (!vence) return '';
  return new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' }).format(
    new Date(vence),
  );
}

/** A date input's day as its last second in Buenos Aires (no daylight saving: -03:00); null when empty. */
export function inputAVence(dia) {
  return dia ? `${dia}T23:59:59-03:00` : null;
}

/** A deadline as `dd/mm` in Buenos Aires (built by hand: ICU builds differ on es-AR's 2-digit day). */
export function diaCorto(vence) {
  const [, mes, dia] = venceAInput(vence).split('-');
  return `${dia}/${mes}`;
}

/** Odoo 18 `project.task.state` codes, as shown here (an unknown code shows as it comes). */
export const ESTADOS = {
  '01_in_progress': { texto: 'En progreso', tono: 'info' },
  '02_changes_requested': { texto: 'Cambios pedidos', tono: 'warning' },
  '03_approved': { texto: 'Aprobada', tono: 'success' },
  '04_waiting_normal': { texto: 'Esperando', tono: 'neutral' },
  '1_done': { texto: 'Hecha', tono: 'success' },
  '1_canceled': { texto: 'Cancelada', tono: 'danger' },
};

/**
 * The reason of a failed call for the user: the proxy's `{error: {code, message}}` envelope (odoo, 16:27), else a
 * `{detail}` text, else FastAPI's 422 list, else `porDefecto`. Same rule as the Calendario screen's `motivo`.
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
