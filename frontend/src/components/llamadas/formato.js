// Dates, durations and labels of the call log. Times are Buenos Aires', whatever the browser's zone.
const ZONA = 'America/Argentina/Buenos_Aires';
const FECHA = new Intl.DateTimeFormat('es-AR', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: ZONA });
const HORA = new Intl.DateTimeFormat('es-AR', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: ZONA });

export const fecha = (iso) => FECHA.format(new Date(iso));
export const hora = (iso) => HORA.format(new Date(iso));
export const fechaHora = (iso) => `${fecha(iso)} ${hora(iso)}`;
/** "2026-12-22" -> "22/12/2026", with no time zone in between. */
export const dia = (iso) => iso.split('-').reverse().join('/');

/** 75 -> "1:15"; 3675 -> "1:01:15". */
export const duracion = (segundos) => {
  const total = Math.max(0, Math.floor(segundos || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
};

export const DIRECCIONES = { entrante: 'Entrante', saliente: 'Saliente', interna: 'Interna' };
export const RESULTADOS = { atendida: 'Atendida', perdida: 'Perdida', buzon: 'Buzón', menu: 'Menú/preatendedor' };
