import { describe, expect, it } from 'vitest';
import { formatFichadaTime, rolDeFichada } from './rrhhFichadas';

describe('rolDeFichada', () => {
  it('shows the work-day role the backend computed, not the stored type', () => {
    expect(rolDeFichada({ tipo: 'entrada', rol: 'salida', computa: true })).toEqual({ rol: 'salida', label: 'salida' });
  });

  it('marks a punch between the first and the last as not counted', () => {
    expect(rolDeFichada({ tipo: 'entrada', rol: 'intermedia', computa: false })).toEqual({
      rol: 'intermedia',
      label: 'intermedia, no computa',
    });
  });

  it('falls back to the stored type for a punch without a computed role', () => {
    expect(rolDeFichada({ tipo: 'entrada' })).toEqual({ rol: 'entrada', label: 'entrada' });
  });
});

describe('formatFichadaTime', () => {
  it('shows the Buenos Aires time whatever the offset of the value', () => {
    expect(formatFichadaTime('2026-12-14T17:22:00-03:00')).toBe('17:22');
    expect(formatFichadaTime('2026-12-14T20:22:00+00:00')).toBe('17:22');
  });
});
