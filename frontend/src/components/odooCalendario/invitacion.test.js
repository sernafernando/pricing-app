import { describe, it, expect } from 'vitest';
import { leerArchivoInvitacion, leerIcs, leerInvitacion } from './invitacion';

// "Pegar o arrastrar invitación": Google Calendar / Meet invites read without AI into the "Nuevo evento" form's
// values. Days are Buenos Aires days; `desde`/`hasta` are Buenos Aires times; `dias` is how many days the end is
// after `dia`.
const HOY = '2026-12-21';

const EJEMPLO = [
  'Meet Gauss - MG',
  'Lunes, 21 de diciembre · 15:00 – 16:00',
  'Zona horaria: Hora estándar de Argentina - Córdoba',
  'Información para unirse con Google Meet',
  'Enlace de la videollamada: https://meet.google.com/tcy-aemy-pii',
].join('\n');

describe('odooCalendario/invitacion: pasted text', () => {
  it('reads the owner example field by field', () => {
    expect(leerInvitacion(EJEMPLO, HOY)).toEqual({
      ok: true,
      borrador: {
        nombre: 'Meet Gauss - MG',
        todoElDia: false,
        dia: '2026-12-21',
        diaHasta: '2026-12-21',
        desde: '15:00',
        hasta: '16:00',
        dias: 0,
        ubicacion: 'https://meet.google.com/tcy-aemy-pii',
        descripcion: 'Información para unirse con Google Meet\nEnlace de la videollamada: https://meet.google.com/tcy-aemy-pii',
      },
    });
  });

  it('accepts the time range without spaces and keeps phone and PIN lines in the description', () => {
    const texto = [
      'Revisión semanal',
      'Martes, 22 de diciembre · 9:30–10:15',
      'Zona horaria: Hora estándar de Argentina - Buenos Aires',
      'Enlace de la videollamada: https://meet.google.com/abc-defg-hij',
      'O marca el: (AR) +54 11 0000-0000 PIN: 123 456 789#',
    ].join('\n');
    const { borrador } = leerInvitacion(texto, HOY);
    expect(borrador).toMatchObject({ nombre: 'Revisión semanal', dia: '2026-12-22', desde: '09:30', hasta: '10:15', dias: 0 });
    expect(borrador.descripcion).toBe(
      'Enlace de la videollamada: https://meet.google.com/abc-defg-hij\nO marca el: (AR) +54 11 0000-0000 PIN: 123 456 789#',
    );
  });

  it('a single time lasts one hour and a missing time zone means Argentina', () => {
    const { borrador } = leerInvitacion('Llamada\nMiércoles, 23 de diciembre · 18:00', HOY);
    expect(borrador).toMatchObject({ dia: '2026-12-23', desde: '18:00', hasta: '19:00', dias: 0, ubicacion: '', descripcion: '' });
  });

  it('without a year the date is its next occurrence from today', () => {
    expect(leerInvitacion('Cierre\nViernes, 8 de enero · 10:00 – 11:00', HOY).borrador.dia).toBe('2027-01-08');
    expect(leerInvitacion('Hoy\nLunes, 21 de diciembre · 10:00 – 11:00', HOY).borrador.dia).toBe('2026-12-21');
    expect(leerInvitacion('Con año\n3 de marzo de 2028 · 10:00 – 11:00', HOY).borrador.dia).toBe('2028-03-03');
  });

  it('reads the English Google format, with am/pm and its time zone', () => {
    const texto = [
      'Weekly sync',
      'Monday, December 21 · 3:00 – 4:00pm',
      'Time zone: Argentina Standard Time - Cordoba',
      'Google Meet joining info',
      'Video call link: https://meet.google.com/tcy-aemy-pii',
    ].join('\n');
    expect(leerInvitacion(texto, HOY).borrador).toMatchObject({
      nombre: 'Weekly sync',
      todoElDia: false,
      dia: '2026-12-21',
      desde: '15:00',
      hasta: '16:00',
      dias: 0,
      ubicacion: 'https://meet.google.com/tcy-aemy-pii',
      descripcion: 'Google Meet joining info\nVideo call link: https://meet.google.com/tcy-aemy-pii',
    });
  });

  it('converts another time zone to Buenos Aires time', () => {
    const texto = ['Demo', 'Monday, December 21 · 10:00 – 11:30am', 'Time zone: Eastern Time - New York'].join('\n');
    // New York is UTC-5 in December: 10:00 there is 12:00 in Buenos Aires.
    expect(leerInvitacion(texto, HOY).borrador).toMatchObject({ dia: '2026-12-21', desde: '12:00', hasta: '13:30', dias: 0 });
    const madrid = ['Kickoff', 'Lunes, 21 de diciembre · 23:00 – 23:30', 'Zona horaria: Hora estándar de Europa central - Madrid'].join('\n');
    // Madrid is UTC+1: 23:00 there is 19:00 in Buenos Aires the same day.
    expect(leerInvitacion(madrid, HOY).borrador).toMatchObject({ dia: '2026-12-21', desde: '19:00', hasta: '19:30' });
  });

  it('a timed event that ends another day keeps the extra days', () => {
    const { borrador } = leerInvitacion('Guardia\nLunes, 21 de diciembre, 22:00 – martes, 22 de diciembre, 02:00', HOY);
    expect(borrador).toMatchObject({ todoElDia: false, dia: '2026-12-21', desde: '22:00', hasta: '02:00', dias: 1 });
  });

  it('reads all-day and multi-day all-day invites', () => {
    expect(leerInvitacion('Feriado\nViernes, 25 de diciembre', HOY).borrador).toMatchObject({
      todoElDia: true,
      dia: '2026-12-25',
      diaHasta: '2026-12-25',
    });
    expect(leerInvitacion('Vacaciones\nLunes, 28 de diciembre – viernes, 1 de enero', HOY).borrador).toMatchObject({
      todoElDia: true,
      dia: '2026-12-28',
      diaHasta: '2027-01-01',
    });
    expect(leerInvitacion('Offsite\nDecember 28 – 30', HOY).borrador).toMatchObject({ todoElDia: true, dia: '2026-12-28', diaHasta: '2026-12-30' });
  });

  it('a title that holds a date stays the title', () => {
    expect(leerInvitacion('Cierre 8 de enero\nViernes, 8 de enero · 10:00 – 11:00', HOY).borrador).toMatchObject({
      nombre: 'Cierre 8 de enero',
      dia: '2027-01-08',
      desde: '10:00',
    });
  });

  it('text without a date or a title is refused naming what is missing', () => {
    expect(leerInvitacion('Hola, ¿nos juntamos la semana que viene?', HOY)).toEqual({
      ok: false,
      error: 'No se pudo leer la invitación: falta la fecha (por ejemplo «Lunes, 21 de diciembre · 15:00 – 16:00»).',
    });
    expect(leerInvitacion('Lunes, 21 de diciembre · 15:00 – 16:00', HOY)).toEqual({
      ok: false,
      error: 'No se pudo leer la invitación: falta el título (la primera línea, antes de la fecha).',
    });
    expect(leerInvitacion('   ', HOY)).toEqual({ ok: false, error: 'No se pudo leer la invitación: está vacía.' });
  });

  it('an unknown time zone is refused instead of guessing the time', () => {
    const texto = ['Demo', 'Lunes, 21 de diciembre · 10:00 – 11:00', 'Zona horaria: Hora de Marte - Olympus'].join('\n');
    expect(leerInvitacion(texto, HOY)).toEqual({
      ok: false,
      error: 'No se pudo leer la invitación: no se reconoce la zona horaria «Hora de Marte - Olympus».',
    });
  });
});

const ics = (...lineas) => ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Google Inc//Google Calendar 70.9054//EN', 'METHOD:REQUEST', ...lineas, 'END:VCALENDAR'].join('\r\n');

describe('odooCalendario/invitacion: .ics files', () => {
  it('reads a VEVENT with TZID, folded lines, escaped text and the Meet conference', () => {
    const texto = ics(
      'BEGIN:VEVENT',
      'DTSTART;TZID=America/Argentina/Cordoba:20261221T150000',
      'DTEND;TZID=America/Argentina/Cordoba:20261221T160000',
      'SUMMARY:Meet Gauss - MG',
      'X-GOOGLE-CONFERENCE:https://meet.google.com/tcy-aemy-pii',
      'LOCATION:',
      'DESCRIPTION:Unirse con Google Meet: https://meet.google.com/tcy-aemy-pii\\nPIN: 1',
      ' 23\\, agenda\\; temas',
      'END:VEVENT',
    );
    expect(leerIcs(texto)).toEqual({
      ok: true,
      borrador: {
        nombre: 'Meet Gauss - MG',
        todoElDia: false,
        dia: '2026-12-21',
        diaHasta: '2026-12-21',
        desde: '15:00',
        hasta: '16:00',
        dias: 0,
        ubicacion: 'https://meet.google.com/tcy-aemy-pii',
        descripcion: 'Unirse con Google Meet: https://meet.google.com/tcy-aemy-pii\nPIN: 123, agenda; temas',
      },
    });
  });

  it('reads UTC times (Z) into Buenos Aires time and finds Meet in the description', () => {
    const texto = ics(
      'BEGIN:VEVENT',
      'DTSTART:20261222T130000Z',
      'DTEND:20261222T140000Z',
      'SUMMARY:Revisión',
      'LOCATION:Oficina central',
      'DESCRIPTION:Link: https://meet.google.com/abc-defg-hij',
      'END:VEVENT',
    );
    expect(leerIcs(texto).borrador).toMatchObject({
      nombre: 'Revisión',
      dia: '2026-12-22',
      desde: '10:00',
      hasta: '11:00',
      ubicacion: 'Oficina central',
      descripcion: 'Link: https://meet.google.com/abc-defg-hij',
    });
  });

  it('reads an all-day .ics (exclusive DTEND) and a TZID in another zone', () => {
    const todoElDia = ics('BEGIN:VEVENT', 'DTSTART;VALUE=DATE:20261228', 'DTEND;VALUE=DATE:20261231', 'SUMMARY:Vacaciones', 'END:VEVENT');
    expect(leerIcs(todoElDia).borrador).toMatchObject({ todoElDia: true, dia: '2026-12-28', diaHasta: '2026-12-30' });
    const madrid = ics('BEGIN:VEVENT', 'DTSTART;TZID=Europe/Madrid:20261221T230000', 'DTEND;TZID=Europe/Madrid:20261222T010000', 'SUMMARY:Kickoff', 'END:VEVENT');
    expect(leerIcs(madrid).borrador).toMatchObject({ dia: '2026-12-21', desde: '19:00', hasta: '21:00', dias: 0 });
  });

  it('cuts title, location and description to what the API accepts', () => {
    const largo = ics('BEGIN:VEVENT', 'DTSTART:20261222T130000Z', `SUMMARY:${'t'.repeat(300)}`, `LOCATION:${'l'.repeat(600)}`, `DESCRIPTION:${'d'.repeat(20100)}`, 'END:VEVENT');
    const { borrador } = leerIcs(largo);
    expect([borrador.nombre.length, borrador.ubicacion.length, borrador.descripcion.length]).toEqual([200, 500, 20000]);
  });

  it('a calendar without an event or a start is refused', () => {
    expect(leerIcs(ics())).toEqual({ ok: false, error: 'No se pudo leer el archivo: no tiene ningún evento (VEVENT).' });
    expect(leerIcs(ics('BEGIN:VEVENT', 'SUMMARY:Sin fecha', 'END:VEVENT'))).toEqual({
      ok: false,
      error: 'No se pudo leer el archivo: al evento le falta el inicio (DTSTART).',
    });
  });

  it('only .ics files are read; anything else is refused by name', async () => {
    const archivo = new File([ics('BEGIN:VEVENT', 'DTSTART:20261222T130000Z', 'SUMMARY:Revisión', 'END:VEVENT')], 'invite.ics', {
      type: 'text/calendar',
    });
    expect((await leerArchivoInvitacion(archivo)).borrador).toMatchObject({ nombre: 'Revisión', desde: '10:00', hasta: '11:00' });
    const pdf = new File(['%PDF'], 'invitacion.pdf', { type: 'application/pdf' });
    expect(await leerArchivoInvitacion(pdf)).toEqual({
      ok: false,
      error: 'Solo se aceptan archivos .ics (la invitación de Google Calendar): «invitacion.pdf» no lo es.',
    });
  });
});
