const STATES = { recibido: 'Sin controlar', con_faltantes: 'Con faltantes', controlado: 'Controlado' };

export const units = (n, one, many) => `${n} ${n === 1 ? one : many}`;
export const dayOf = (iso) => iso.split('-').reverse().join('/');

/** "47 de Monitor, 2 de Memoria y 15 de Disco". */
export const joined = (parts) => (parts.length > 1 ? `${parts.slice(0, -1).join(', ')} y ${parts.at(-1)}` : parts[0]);

/** "Sin controlar: faltan 8 series". */
export function purchaseState({ state, missing }) {
  const left = missing === 0 ? 'todas las series cargadas' : `${missing === 1 ? 'falta' : 'faltan'} ${units(missing, 'serie', 'series')}`;
  return `${STATES[state] || 'Recibida'}: ${left}`;
}

/** None loaded: how many to load. Half way: how many are missing. Done: all of them. */
export function progressText({ arrived, pending }) {
  if (pending <= 0) return `${arrived} de ${arrived}`;
  return pending === arrived ? `Seriar ${arrived}` : `Faltan ${pending} de ${arrived}`;
}
