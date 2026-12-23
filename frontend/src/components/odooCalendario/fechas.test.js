import { describe, it, expect } from 'vitest';
import { diasDelMes, diasDeLaSemana, isoLocal, moverEvento, partesLocales, rango, sumarDias, titulo } from './fechas';

// Dates are Buenos Aires days ('YYYY-MM-DD'); times go to the API as ISO with the -03:00 offset.
describe('odooCalendario/fechas', () => {
  it('adds days across month and year ends', () => {
    expect(sumarDias('2026-12-30', 3)).toBe('2027-01-02');
    expect(sumarDias('2026-03-01', -1)).toBe('2026-02-28');
  });

  it('weeks start on Monday', () => {
    expect(diasDeLaSemana('2026-12-09')).toEqual([
      '2026-12-07',
      '2026-12-08',
      '2026-12-09',
      '2026-12-10',
      '2026-12-11',
      '2026-12-12',
      '2026-12-13',
    ]);
    expect(diasDeLaSemana('2026-12-13')[0]).toBe('2026-12-07');
  });

  it('the month grid is whole weeks from the Monday before the 1st', () => {
    const dias = diasDelMes('2026-12-09');
    expect(dias[0]).toBe('2026-11-30');
    expect(dias.length % 7).toBe(0);
    expect(dias.at(-1)).toBe('2027-01-03');
  });

  it('asks the API for the visible range, end exclusive, in Buenos Aires time', () => {
    expect(rango('dia', '2026-12-09')).toEqual({ desde: '2026-12-09T00:00:00-03:00', hasta: '2026-12-10T00:00:00-03:00' });
    expect(rango('semana', '2026-12-09')).toEqual({ desde: '2026-12-07T00:00:00-03:00', hasta: '2026-12-14T00:00:00-03:00' });
    expect(rango('mes', '2026-12-09')).toEqual({ desde: '2026-11-30T00:00:00-03:00', hasta: '2027-01-04T00:00:00-03:00' });
  });

  it('titles each view', () => {
    expect(titulo('mes', '2026-12-09')).toBe('Diciembre de 2026');
    expect(titulo('semana', '2026-12-09')).toBe('7 al 13 de diciembre de 2026');
    expect(titulo('semana', '2026-12-30')).toBe('28 de diciembre de 2026 al 3 de enero de 2027');
    expect(titulo('dia', '2026-12-09')).toBe('Miércoles 9 de diciembre de 2026');
  });

  it('reads an API time as its Buenos Aires day and minutes', () => {
    expect(partesLocales('2026-12-09T13:30:00Z')).toEqual({ dia: '2026-12-09', minutos: 10 * 60 + 30 });
    expect(partesLocales('2026-12-10T02:00:00Z')).toEqual({ dia: '2026-12-09', minutos: 23 * 60 });
    expect(isoLocal('2026-12-09', 10 * 60 + 30)).toBe('2026-12-09T10:30:00-03:00');
  });

  it('moving keeps the duration: to a day keeps the time, to a slot takes its time', () => {
    const ev = { inicio: '2026-12-09T13:00:00Z', fin: '2026-12-09T14:30:00Z', todo_el_dia: false };
    expect(moverEvento(ev, { dia: '2026-12-11' })).toEqual({ inicio: '2026-12-11T10:00:00-03:00', fin: '2026-12-11T11:30:00-03:00' });
    expect(moverEvento(ev, { dia: '2026-12-10', minutos: 15 * 60 })).toEqual({
      inicio: '2026-12-10T15:00:00-03:00',
      fin: '2026-12-10T16:30:00-03:00',
    });
    // All-day: dates, end inclusive (a two-day event keeps two days).
    const todoElDia = { inicio: '2026-12-09', fin: '2026-12-10', todo_el_dia: true };
    expect(moverEvento(todoElDia, { dia: '2026-12-14' })).toEqual({ inicio: '2026-12-14', fin: '2026-12-15' });
    expect(moverEvento(todoElDia, { dia: '2026-12-14', minutos: 600 })).toEqual({ inicio: '2026-12-14', fin: '2026-12-15' });
  });
});
