import { describe, it, expect } from 'vitest';
import {
  SECCIONES_PREDETERMINADAS,
  aColumnas,
  columnasGrilla,
  desdeColumnas,
  mover,
} from './secciones';

describe('WhatsApp inbox sections', () => {
  it('defaults to list, conversation and customer panel at 320 and 340 px', () => {
    expect(SECCIONES_PREDETERMINADAS).toEqual({ orden: ['lista', 'conversacion', 'panel'], anchos: { lista: 320, panel: 340 } });
    expect(columnasGrilla(SECCIONES_PREDETERMINADAS)).toBe('320px minmax(0, 1fr) 340px');
  });

  it('builds the grid in the saved order; the conversation always takes the rest', () => {
    const s = { orden: ['panel', 'conversacion', 'lista'], anchos: { lista: 360, panel: 420 } };
    expect(columnasGrilla(s)).toBe('420px minmax(0, 1fr) 360px');
  });

  it('round-trips through the saved layout and ignores what it does not know', () => {
    const s = { orden: ['conversacion', 'lista', 'panel'], anchos: { lista: 300, panel: 400 } };
    expect(desdeColumnas(aColumnas(s))).toEqual(s);
    expect(aColumnas(s)).toEqual({
      visibility: { lista: true, conversacion: true, panel: true },
      order: ['conversacion', 'lista', 'panel'],
      widths: { lista: 300, panel: 400 },
    });
    // Nothing saved, a broken order or an out-of-range width fall back to the defaults.
    expect(desdeColumnas(null)).toEqual(SECCIONES_PREDETERMINADAS);
    expect(desdeColumnas({ order: ['lista', 'lista', 'x'], widths: { lista: 9000 } })).toEqual({
      orden: ['lista', 'conversacion', 'panel'],
      anchos: { lista: 560, panel: 340 },
    });
  });

  it('moves a section one place left or right, never past the ends', () => {
    const s = SECCIONES_PREDETERMINADAS;
    expect(mover(s, 'panel', -1).orden).toEqual(['lista', 'panel', 'conversacion']);
    expect(mover(s, 'lista', 1).orden).toEqual(['conversacion', 'lista', 'panel']);
    expect(mover(s, 'lista', -1)).toBe(s);
    expect(mover(s, 'panel', 1)).toBe(s);
  });
});
