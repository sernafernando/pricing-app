/**
 * "Pegar o arrastrar invitación": reads a Google Calendar / Meet invite, pasted as text or dropped as Google's
 * `invite.ics`, into the "Nuevo evento" form's values (`borrador`). Deterministic, no AI: what it cannot read is
 * refused naming what is missing, and the person always reviews the form before saving.
 *
 * Every reader answers `{ ok: true, borrador }` or `{ ok: false, error }`. `borrador` holds Buenos Aires days and
 * times, like the form: `dia`, `desde`, `hasta`, `dias` (days from `dia` to the end) or, all-day, `dia`/`diaHasta`.
 */
import { diferenciaDias, horaTexto, partesLocales, sumarDias } from './fechas';

const BUENOS_AIRES = 'America/Argentina/Buenos_Aires';
const MAX_NOMBRE = 200;
// The API's limits (EventoCalendarioCrear): longer text would be refused on save.
const MAX_UBICACION = 500;
const MAX_DESCRIPCION = 20000;
const MESES = {
  enero: 1, febrero: 2, marzo: 3, abril: 4, mayo: 5, junio: 6, julio: 7, agosto: 8, septiembre: 9, setiembre: 9,
  octubre: 10, noviembre: 11, diciembre: 12, january: 1, february: 2, march: 3, april: 4, may: 5, june: 6, july: 7,
  august: 8, september: 9, october: 10, november: 11, december: 12,
};
const MES = `(${Object.keys(MESES).join('|')})`;
const FECHA_ES = new RegExp(`(\\d{1,2})\\s+de\\s+${MES}(?:\\s+(?:de|del)\\s+(\\d{4}))?`);
const FECHA_EN = new RegExp(`${MES}\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:,?\\s+(\\d{4}))?`);
const MERIDIANO = '(a\\.?\\s?m\\.?|p\\.?\\s?m\\.?)';
const HORA = new RegExp(`(\\d{1,2}):(\\d{2})\\s*${MERIDIANO}?|(\\d{1,2})\\s*${MERIDIANO}`);
const MEET = /https:\/\/meet\.google\.com\/[a-z0-9-]+/i;
const ZONA_LINEA = /^\s*(?:zona horaria|time zone)\s*:\s*(.+)$/i;

// Google names a zone "<zone name> - <city>": the city decides. Keys without accents, lower case.
const CIUDADES = {
  'buenos aires': BUENOS_AIRES, cordoba: BUENOS_AIRES, mendoza: BUENOS_AIRES, salta: BUENOS_AIRES, tucuman: BUENOS_AIRES,
  jujuy: BUENOS_AIRES, ushuaia: BUENOS_AIRES, 'san juan': BUENOS_AIRES, 'san luis': BUENOS_AIRES, catamarca: BUENOS_AIRES,
  'la rioja': BUENOS_AIRES, 'rio gallegos': BUENOS_AIRES,
  montevideo: 'America/Montevideo', santiago: 'America/Santiago', 'sao paulo': 'America/Sao_Paulo',
  asuncion: 'America/Asuncion', 'la paz': 'America/La_Paz', lima: 'America/Lima', bogota: 'America/Bogota',
  caracas: 'America/Caracas', 'ciudad de mexico': 'America/Mexico_City', 'mexico city': 'America/Mexico_City',
  panama: 'America/Panama', guatemala: 'America/Guatemala', 'santo domingo': 'America/Santo_Domingo',
  'puerto rico': 'America/Puerto_Rico', 'la habana': 'America/Havana', havana: 'America/Havana',
  'new york': 'America/New_York', 'nueva york': 'America/New_York', toronto: 'America/Toronto', montreal: 'America/Toronto',
  chicago: 'America/Chicago', denver: 'America/Denver', phoenix: 'America/Phoenix', 'los angeles': 'America/Los_Angeles',
  vancouver: 'America/Vancouver', anchorage: 'America/Anchorage', honolulu: 'Pacific/Honolulu',
  madrid: 'Europe/Madrid', barcelona: 'Europe/Madrid', london: 'Europe/London', londres: 'Europe/London',
  dublin: 'Europe/Dublin', lisboa: 'Europe/Lisbon', lisbon: 'Europe/Lisbon', paris: 'Europe/Paris', berlin: 'Europe/Berlin',
  roma: 'Europe/Rome', rome: 'Europe/Rome', amsterdam: 'Europe/Amsterdam', zurich: 'Europe/Zurich',
  dubai: 'Asia/Dubai', kolkata: 'Asia/Kolkata', calcuta: 'Asia/Kolkata', singapore: 'Asia/Singapore',
  singapur: 'Asia/Singapore', shanghai: 'Asia/Shanghai', 'hong kong': 'Asia/Hong_Kong', tokyo: 'Asia/Tokyo',
  tokio: 'Asia/Tokyo', sydney: 'Australia/Sydney', sidney: 'Australia/Sydney',
};

const sinAcentos = (s) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
const falla = (error) => ({ ok: false, error });
const dosDigitos = (n) => String(n).padStart(2, '0');
const diaTexto = (a, m, d) => `${a}-${dosDigitos(m)}-${dosDigitos(d)}`;
const esDiaValido = (a, m, d) => {
  const f = new Date(Date.UTC(a, m - 1, d));
  return f.getUTCFullYear() === a && f.getUTCMonth() === m - 1 && f.getUTCDate() === d;
};

const formatos = new Map();
const zonaValida = (zona) => {
  try {
    return Boolean(new Intl.DateTimeFormat('en-US', { timeZone: zona }));
  } catch {
    return false;
  }
};
// Minutes a zone is ahead of UTC at an instant.
function desfase(zona, ms) {
  if (typeof zona === 'number') return zona;
  if (!formatos.has(zona)) {
    formatos.set(
      zona,
      new Intl.DateTimeFormat('en-US', { timeZone: zona, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric' }),
    );
  }
  const p = Object.fromEntries(formatos.get(zona).formatToParts(new Date(ms)).map(({ type, value }) => [type, Number(value)]));
  return Math.round((Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute) - Math.floor(ms / 60000) * 60000) / 60000);
}
// The instant of a wall-clock time in a zone (an IANA name, or a fixed offset in minutes).
function instante(dia, minutos, zona) {
  const [a, m, d] = dia.split('-').map(Number);
  const pared = Date.UTC(a, m - 1, d) + minutos * 60000;
  let ms = pared - desfase(zona, pared) * 60000;
  ms = pared - desfase(zona, ms) * 60000;
  return ms;
}

function borradorConHora(inicioMs, finMs, campos) {
  const a = partesLocales(new Date(inicioMs).toISOString());
  const b = partesLocales(new Date(finMs).toISOString());
  return {
    ok: true,
    borrador: {
      nombre: campos.nombre,
      todoElDia: false,
      dia: a.dia,
      diaHasta: a.dia,
      desde: horaTexto(a.minutos),
      hasta: horaTexto(b.minutos),
      dias: diferenciaDias(a.dia, b.dia),
      ubicacion: campos.ubicacion,
      descripcion: campos.descripcion,
    },
  };
}

function borradorTodoElDia(dia, diaHasta, campos) {
  return {
    ok: true,
    borrador: {
      nombre: campos.nombre,
      todoElDia: true,
      dia,
      diaHasta: diaHasta < dia ? dia : diaHasta,
      desde: '09:00',
      hasta: '10:00',
      dias: 0,
      ubicacion: campos.ubicacion,
      descripcion: campos.descripcion,
    },
  };
}

/** The zone of a "Zona horaria:" / "Time zone:" value: its city, an Argentine name, or a GMT/UTC offset. */
function zonaDeTexto(valor) {
  const texto = sinAcentos(valor).trim();
  const offset = texto.match(/(?:gmt|utc)\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?/);
  if (offset) return (offset[1] === '-' ? -1 : 1) * (Number(offset[2]) * 60 + Number(offset[3] ?? 0));
  const ciudad = texto.includes(' - ') ? texto.slice(texto.lastIndexOf(' - ') + 3).trim() : null;
  if (ciudad && CIUDADES[ciudad]) return CIUDADES[ciudad];
  if (texto.includes('argentina')) return BUENOS_AIRES;
  if (/^(?:utc|gmt|tiempo universal coordinado|coordinated universal time)$/.test(texto)) return 0;
  return null;
}

// One side of a date line ("lunes, 21 de diciembre, 15:00"): its date, a bare number and its time.
function lado(texto) {
  let resto = texto;
  let fecha = null;
  const es = resto.match(FECHA_ES);
  const en = es ? null : resto.match(FECHA_EN);
  if (es) fecha = { d: Number(es[1]), m: MESES[es[2]], a: es[3] ? Number(es[3]) : null };
  if (en) fecha = { d: Number(en[2]), m: MESES[en[1]], a: en[3] ? Number(en[3]) : null };
  if (es || en) resto = resto.replace((es || en)[0], ' ');
  const h = resto.match(HORA);
  let hora = null;
  if (h) {
    const mer = (h[3] ?? h[5])?.replace(/[\s.]/g, '') ?? null;
    hora = { h: Number(h[1] ?? h[4]), min: Number(h[2] ?? 0), mer };
    resto = resto.replace(h[0], ' ');
  }
  const suelto = resto.match(/^\D*?(\d{1,2})\D*$/);
  return { fecha, hora, numero: suelto ? Number(suelto[1]) : null };
}

const a24 = ({ h, min }, mer) => {
  let horas = h % 12;
  if (mer === 'pm') horas += 12;
  if (!mer) horas = h;
  return horas * 60 + min;
};

// A date without a year: its next occurrence from today (today included).
function conAnio(fecha, hoy, desde) {
  if (fecha.a) return esDiaValido(fecha.a, fecha.m, fecha.d) ? diaTexto(fecha.a, fecha.m, fecha.d) : null;
  const base = desde ?? hoy;
  let anio = Number(base.slice(0, 4));
  if (diaTexto(anio, fecha.m, fecha.d) < base) anio += 1;
  return esDiaValido(anio, fecha.m, fecha.d) ? diaTexto(anio, fecha.m, fecha.d) : null;
}

/** A Google date line as `{ todoElDia, dia, diaHasta }` or `{ dia, inicio, diaFin, fin }` (wall minutes), else null. */
function leerLineaFecha(linea, hoy) {
  const partes = sinAcentos(linea).replace(/·/g, ',').split(/\s*[–—]\s*|\s+-\s+/);
  if (partes.length > 2) return null;
  const izq = lado(partes[0]);
  const der = partes[1] != null ? lado(partes[1]) : null;
  let fechaIzq = izq.fecha;
  // "21 – 23 de diciembre": the left side borrows the right side's month and year.
  if (!fechaIzq && izq.numero != null && der?.fecha) fechaIzq = { ...der.fecha, d: izq.numero };
  if (!fechaIzq) return null;
  // "Monday, December 21 · 3 – 4pm": a bare number next to a date is an hour when the other side has one.
  if (!izq.hora && izq.fecha && izq.numero != null && der?.hora) izq.hora = { h: izq.numero, min: 0, mer: null };
  const dia = conAnio(fechaIzq, hoy);
  if (!dia) return null;

  if (!izq.hora) {
    if (der?.hora) return null;
    let diaHasta = dia;
    if (der?.fecha) diaHasta = conAnio(der.fecha, hoy, dia);
    else if (der?.numero != null) diaHasta = conAnio({ ...fechaIzq, d: der.numero, a: null }, hoy, dia);
    else if (der) return null;
    return diaHasta ? { todoElDia: true, dia, diaHasta } : null;
  }

  let inicio = a24(izq.hora, izq.hora.mer);
  if (!der) return { todoElDia: false, dia, inicio, diaFin: dia, fin: inicio + 60, sumarMinutos: true };
  if (!der.hora) return null;
  const fin = a24(der.hora, der.hora.mer);
  // "3:00 – 4:00pm": the start takes the end's am/pm unless that would put it after the end.
  if (!izq.hora.mer && der.hora.mer && izq.hora.h < 12) {
    const conMer = a24(izq.hora, der.hora.mer);
    if (der.fecha || conMer <= fin) inicio = conMer;
  }
  let diaFin = der.fecha ? conAnio(der.fecha, hoy, dia) : dia;
  if (!diaFin) return null;
  if (!der.fecha && fin <= inicio) diaFin = sumarDias(dia, 1);
  return { todoElDia: false, dia, inicio, diaFin, fin };
}

/**
 * A pasted Google Calendar / Meet invite (Spanish or English): first line the title, then the date line
 * ("Lunes, 21 de diciembre · 15:00 – 16:00", "Monday, December 21 · 3:00 – 4:00pm", all-day or several days), the
 * optional "Zona horaria:" / "Time zone:" line (Argentina when missing) and any other line (Meet link, phone, PIN),
 * which goes to the description. The Meet link is also the location. `hoy` is today's Buenos Aires day.
 */
export function leerInvitacion(texto, hoy) {
  const lineas = String(texto ?? '')
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (lineas.length === 0) return falla('No se pudo leer la invitación: está vacía.');
  // The first line is the title even when it holds a date ("Cierre 8 de enero"): the date is searched after it.
  let indice = -1;
  let fecha = null;
  for (let i = 1; i < lineas.length && indice < 0; i += 1) {
    fecha = leerLineaFecha(lineas[i], hoy);
    if (fecha) indice = i;
  }
  if (indice < 0 && leerLineaFecha(lineas[0], hoy)) {
    return falla('No se pudo leer la invitación: falta el título (la primera línea, antes de la fecha).');
  }
  if (indice < 0) return falla('No se pudo leer la invitación: falta la fecha (por ejemplo «Lunes, 21 de diciembre · 15:00 – 16:00»).');

  let zona = BUENOS_AIRES;
  const resto = [];
  for (let i = 1; i < lineas.length; i += 1) {
    if (i === indice) continue;
    const z = lineas[i].match(ZONA_LINEA);
    if (z) {
      zona = zonaDeTexto(z[1]);
      if (zona == null) return falla(`No se pudo leer la invitación: no se reconoce la zona horaria «${z[1].trim()}».`);
    } else {
      resto.push(lineas[i]);
    }
  }
  const campos = {
    nombre: lineas[0].slice(0, MAX_NOMBRE),
    ubicacion: (lineas.join('\n').match(MEET)?.[0] ?? '').slice(0, MAX_UBICACION),
    descripcion: resto.join('\n').slice(0, MAX_DESCRIPCION),
  };
  if (fecha.todoElDia) return borradorTodoElDia(fecha.dia, fecha.diaHasta, campos);
  const inicioMs = instante(fecha.dia, fecha.inicio, zona);
  const finMs = fecha.sumarMinutos ? inicioMs + 60 * 60000 : instante(fecha.diaFin, fecha.fin, zona);
  return borradorConHora(inicioMs, finMs, campos);
}

// --- .ics (RFC 5545) ---

const desescapar = (v) => v.replace(/\\([nN\\;,])/g, (_, c) => (c === 'n' || c === 'N' ? '\n' : c));

function propiedad(linea) {
  let comillas = false;
  for (let i = 0; i < linea.length; i += 1) {
    const c = linea[i];
    if (c === '"') comillas = !comillas;
    else if (c === ':' && !comillas) {
      const [nombre, ...params] = linea.slice(0, i).split(';');
      const parametros = Object.fromEntries(
        params.map((p) => {
          const [k, ...v] = p.split('=');
          return [k.toUpperCase(), v.join('=').replace(/^"|"$/g, '')];
        }),
      );
      return { nombre: nombre.toUpperCase(), parametros, valor: linea.slice(i + 1) };
    }
  }
  return null;
}

// A DTSTART/DTEND as `{ dia }` (a date) or `{ ms }` (an instant), else `{ error }`.
function momento(prop) {
  const v = prop.valor.trim();
  const fecha = v.match(/^(\d{4})(\d{2})(\d{2})$/);
  if (fecha || prop.parametros.VALUE === 'DATE') {
    if (!fecha || !esDiaValido(Number(fecha[1]), Number(fecha[2]), Number(fecha[3]))) return { error: `la fecha «${v}» no es válida` };
    return { dia: `${fecha[1]}-${fecha[2]}-${fecha[3]}` };
  }
  const p = v.match(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z)?$/);
  if (!p || !esDiaValido(Number(p[1]), Number(p[2]), Number(p[3]))) return { error: `la fecha «${v}» no es válida` };
  const dia = `${p[1]}-${p[2]}-${p[3]}`;
  const minutos = Number(p[4]) * 60 + Number(p[5]);
  if (p[7]) return { ms: instante(dia, minutos, 0) };
  const tzid = prop.parametros.TZID;
  // Without TZID or Z the time is "floating": the person's own, Buenos Aires.
  const zona = tzid ?? BUENOS_AIRES;
  if (!zonaValida(zona)) return { error: `no se reconoce la zona horaria «${tzid}»` };
  return { ms: instante(dia, minutos, zona) };
}

function duracionMinutos(valor) {
  const d = valor?.trim().match(/^P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?$/);
  if (!d) return null;
  return Number(d[1] ?? 0) * 7 * 1440 + Number(d[2] ?? 0) * 1440 + Number(d[3] ?? 0) * 60 + Number(d[4] ?? 0);
}

/**
 * The first VEVENT of an iCalendar text (Google's invite.ics): SUMMARY, DTSTART/DTEND with TZID, Z, floating time or
 * a date (all-day, exclusive end), DESCRIPTION, LOCATION and the Meet link (X-GOOGLE-CONFERENCE, else in the text).
 */
export function leerIcs(texto) {
  const lineas = String(texto ?? '')
    .replace(/\r?\n[ \t]/g, '')
    .split(/\r?\n/);
  const props = {};
  let dentro = false;
  let anidado = 0;
  let encontrado = false;
  for (const linea of lineas) {
    const l = linea.trim().toUpperCase();
    if (!dentro) {
      if (l === 'BEGIN:VEVENT') {
        dentro = true;
        encontrado = true;
      }
      continue;
    }
    if (l === 'END:VEVENT' && anidado === 0) break;
    if (l.startsWith('BEGIN:')) anidado += 1;
    else if (l.startsWith('END:')) anidado -= 1;
    else if (anidado === 0) {
      const p = propiedad(linea);
      if (p && !(p.nombre in props)) props[p.nombre] = p;
    }
  }
  if (!encontrado) return falla('No se pudo leer el archivo: no tiene ningún evento (VEVENT).');
  if (!props.DTSTART) return falla('No se pudo leer el archivo: al evento le falta el inicio (DTSTART).');
  const nombre = desescapar(props.SUMMARY?.valor ?? '').trim();
  if (!nombre) return falla('No se pudo leer el archivo: al evento le falta el título (SUMMARY).');

  const descripcion = desescapar(props.DESCRIPTION?.valor ?? '')
    .split('\n')
    .filter((l) => !/^-?::~[:~]*::-?$/.test(l.trim()))
    .join('\n')
    .trim();
  const lugar = desescapar(props.LOCATION?.valor ?? '').trim();
  const meet = props['X-GOOGLE-CONFERENCE']?.valor.trim().match(MEET)?.[0] ?? `${descripcion}\n${lugar}`.match(MEET)?.[0] ?? '';
  const campos = {
    nombre: nombre.slice(0, MAX_NOMBRE),
    ubicacion: (lugar || meet).slice(0, MAX_UBICACION),
    descripcion: descripcion.slice(0, MAX_DESCRIPCION),
  };

  const inicio = momento(props.DTSTART);
  if (inicio.error) return falla(`No se pudo leer el archivo: ${inicio.error}.`);
  const fin = props.DTEND ? momento(props.DTEND) : null;
  if (fin?.error) return falla(`No se pudo leer el archivo: ${fin.error}.`);
  const duracion = duracionMinutos(props.DURATION?.valor);

  if (inicio.dia) {
    let hasta = inicio.dia;
    if (fin?.dia) hasta = sumarDias(fin.dia, -1);
    else if (duracion) hasta = sumarDias(inicio.dia, Math.max(Math.ceil(duracion / 1440) - 1, 0));
    return borradorTodoElDia(inicio.dia, hasta, campos);
  }
  let finMs = inicio.ms + (duracion ?? 60) * 60000;
  if (fin?.ms != null) finMs = fin.ms;
  if (finMs <= inicio.ms) finMs = inicio.ms + 60 * 60000;
  return borradorConHora(inicio.ms, finMs, campos);
}

const textoDeArchivo = (archivo) =>
  typeof archivo.text === 'function'
    ? archivo.text()
    : new Promise((resolver, rechazar) => {
        const lector = new FileReader();
        lector.onload = () => resolver(String(lector.result));
        lector.onerror = () => rechazar(lector.error);
        lector.readAsText(archivo);
      });

/** A dropped or picked file: only `.ics` files are read. */
export async function leerArchivoInvitacion(archivo) {
  if (!/\.ics$/i.test(archivo?.name ?? '')) {
    return falla(`Solo se aceptan archivos .ics (la invitación de Google Calendar): «${archivo?.name ?? 'sin nombre'}» no lo es.`);
  }
  try {
    return leerIcs(await textoDeArchivo(archivo));
  } catch {
    return falla(`No se pudo leer el archivo «${archivo.name}».`);
  }
}
