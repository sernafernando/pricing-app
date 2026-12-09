import { describe, it, expect } from 'vitest';
import {
  ajustar,
  SECCIONES_PREDETERMINADAS,
  aColumnas,
  columnasGrilla,
  desdeColumnas,
  maximo,
  mover,
  redimensionar,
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

  it('resizes the list and the panel within their limits; the conversation keeps at least 360 px', () => {
    const s = SECCIONES_PREDETERMINADAS;
    expect(redimensionar(s, 'lista', 400, 1440).anchos.lista).toBe(400);
    expect(redimensionar(s, 'lista', 100, 1440).anchos.lista).toBe(240);
    expect(redimensionar(s, 'panel', 5000, 1440).anchos.panel).toBe(600);
    // 1000 px wide: 1000 - 340 (panel) - 360 (conversation) leaves 300 for the list.
    expect(redimensionar(s, 'lista', 500, 1000).anchos.lista).toBe(300);
    expect(redimensionar(s, 'conversacion', 500, 1440)).toBe(s);
  });

  it('what is painted always leaves the conversation 360 px: the panel gives way first, then the list', () => {
    const s = { orden: ['lista', 'conversacion', 'panel'], anchos: { lista: 560, panel: 600 } };
    // 1200 px: 560 + 600 + 360 is 320 too many; the panel gives 320 (down to 280).
    expect(ajustar(s, 1200).anchos).toEqual({ lista: 560, panel: 280 });
    // 1000 px: the panel stops at its minimum (280) and the list gives the rest (down to 360).
    expect(ajustar(s, 1000).anchos).toEqual({ lista: 360, panel: 280 });
    // Never below the minimums, even on a page too narrow for all three.
    expect(ajustar(s, 600).anchos).toEqual({ lista: 240, panel: 280 });
    // Room enough, a hidden panel, or an unknown page width: unchanged.
    expect(ajustar(s, 1600)).toBe(s);
    expect(ajustar({ ...s, orden: ['lista', 'conversacion'] }, 1000).anchos).toEqual({ lista: 560, panel: 600 });
    expect(ajustar(s, Infinity)).toBe(s);
  });

  it('a hidden panel (no open chat) does not take room from the list', () => {
    const s = SECCIONES_PREDETERMINADAS;
    const sinPanel = ['lista', 'conversacion'];
    // 800 px: with the panel shown, 800 - 340 - 360 leaves less than the list's minimum; without it, 440.
    expect(maximo(s, 'lista', 800)).toBe(240);
    expect(maximo(s, 'lista', 800, sinPanel)).toBe(440);
    expect(redimensionar(s, 'lista', 500, 800, sinPanel).anchos.lista).toBe(440);
    // Unknown page width: the section's own limit.
    expect(maximo(s, 'panel', Infinity)).toBe(600);
  });
});
