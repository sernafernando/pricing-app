/**
 * Date helpers of the Odoo calendar screen. Days are Buenos Aires days as 'YYYY-MM-DD' strings; times go to the API
 * as ISO with the -03:00 offset (Argentina has had no daylight saving since 2009) and come back in any offset.
 * All-day events use plain dates with an inclusive end.
 */

const ZONA = 'America/Argentina/Buenos_Aires';
const OFFSET = '-03:00';
const MESES = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
const DIAS = ['domingo', 'lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado'];
export const DIAS_CORTOS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];

const PARTES = new Intl.DateTimeFormat('en-CA', {
  timeZone: ZONA,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

const aUtc = (dia) => {
  const [a, m, d] = dia.split('-').map(Number);
  return Date.UTC(a, m - 1, d);
};
const deUtc = (ms) => new Date(ms).toISOString().slice(0, 10);
const mayuscula = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const partesDia = (dia) => {
  const f = new Date(aUtc(dia));
  return { anio: f.getUTCFullYear(), mes: f.getUTCMonth(), num: f.getUTCDate(), semana: f.getUTCDay() };
};

export const sumarDias = (dia, n) => deUtc(aUtc(dia) + n * 86400000);
export const diferenciaDias = (desde, hasta) => Math.round((aUtc(hasta) - aUtc(desde)) / 86400000);

/** Today in Buenos Aires. */
export const hoy = (ahora = new Date()) => partesLocales(ahora.toISOString()).dia;

/** The Monday-first week that holds `dia`. */
export function diasDeLaSemana(dia) {
  const lunes = sumarDias(dia, -((partesDia(dia).semana + 6) % 7));
  return Array.from({ length: 7 }, (_, i) => sumarDias(lunes, i));
}

/** Whole weeks from the Monday before the 1st to the Sunday after the last day. */
export function diasDelMes(dia) {
  const primero = `${dia.slice(0, 8)}01`;
  const { anio, mes } = partesDia(dia);
  const ultimo = deUtc(Date.UTC(anio, mes + 1, 0));
  const desde = diasDeLaSemana(primero)[0];
  const hasta = diasDeLaSemana(ultimo)[6];
  return Array.from({ length: diferenciaDias(desde, hasta) + 1 }, (_, i) => sumarDias(desde, i));
}

export const diasDeVista = (vista, dia) => (vista === 'mes' ? diasDelMes(dia) : vista === 'semana' ? diasDeLaSemana(dia) : [dia]);

export const isoLocal = (dia, minutos) =>
  `${dia}T${String(Math.floor(minutos / 60)).padStart(2, '0')}:${String(minutos % 60).padStart(2, '0')}:00${OFFSET}`;

/** The API range of a view: from its first day's 00:00 to the day after its last, in Buenos Aires time. */
export function rango(vista, dia) {
  const dias = diasDeVista(vista, dia);
  return { desde: isoLocal(dias[0], 0), hasta: isoLocal(sumarDias(dias.at(-1), 1), 0) };
}

/** One step back or forward in the view. */
export function paso(vista, dia, sentido) {
  if (vista === 'dia') return sumarDias(dia, sentido);
  if (vista === 'semana') return sumarDias(dia, 7 * sentido);
  const { anio, mes } = partesDia(dia);
  return deUtc(Date.UTC(anio, mes + sentido, 1));
}

export const fechaLarga = (dia, conAnio = true) => {
  const { anio, mes, num } = partesDia(dia);
  return `${num} de ${MESES[mes]}${conAnio ? ` de ${anio}` : ''}`;
};
export const nombreDia = (dia) => mayuscula(DIAS[partesDia(dia).semana]);

export function titulo(vista, dia) {
  const { anio, mes } = partesDia(dia);
  if (vista === 'mes') return `${mayuscula(MESES[mes])} de ${anio}`;
  if (vista === 'dia') return `${nombreDia(dia)} ${fechaLarga(dia)}`;
  const [lunes, , , , , , domingo] = diasDeLaSemana(dia);
  const a = partesDia(lunes);
  const b = partesDia(domingo);
  if (a.anio !== b.anio) return `${fechaLarga(lunes)} al ${fechaLarga(domingo)}`;
  if (a.mes !== b.mes) return `${fechaLarga(lunes, false)} al ${fechaLarga(domingo)}`;
  return `${a.num} al ${fechaLarga(domingo)}`;
}

/** An API time as its Buenos Aires day and minutes since midnight. */
export function partesLocales(iso) {
  const p = Object.fromEntries(PARTES.formatToParts(new Date(iso)).map(({ type, value }) => [type, value]));
  return { dia: `${p.year}-${p.month}-${p.day}`, minutos: Number(p.hour) * 60 + Number(p.minute) };
}

export const horaTexto = (minutos) => `${String(Math.floor(minutos / 60)).padStart(2, '0')}:${String(minutos % 60).padStart(2, '0')}`;

/** The Buenos Aires days an event covers (all-day: inclusive end; timed: the end's day unless it ends at 00:00). */
export function diasDelEvento(ev) {
  if (ev.todo_el_dia) return { desde: ev.inicio.slice(0, 10), hasta: ev.fin.slice(0, 10) };
  const a = partesLocales(ev.inicio);
  const b = partesLocales(ev.fin);
  const hasta = b.minutos === 0 && b.dia > a.dia ? sumarDias(b.dia, -1) : b.dia;
  return { desde: a.dia, hasta: hasta < a.dia ? a.dia : hasta };
}

/**
 * The new start and end of an event dropped on a day (month view: keeps its time) or a slot (`minutos`: takes the
 * slot's time). The duration never changes; all-day events move by whole days.
 */
export function moverEvento(ev, destino) {
  if (ev.todo_el_dia) {
    const dias = diferenciaDias(ev.inicio.slice(0, 10), ev.fin.slice(0, 10));
    return { inicio: destino.dia, fin: sumarDias(destino.dia, dias) };
  }
  const duracion = Math.round((Date.parse(ev.fin) - Date.parse(ev.inicio)) / 60000);
  const minutos = destino.minutos ?? partesLocales(ev.inicio).minutos;
  const inicioMs = aUtc(destino.dia) + minutos * 60000;
  const finMs = inicioMs + duracion * 60000;
  const fin = deUtc(finMs);
  const finMin = Math.round((finMs - aUtc(fin)) / 60000);
  return { inicio: isoLocal(destino.dia, minutos), fin: isoLocal(fin, finMin) };
}
