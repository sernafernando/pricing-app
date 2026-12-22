import { describe, it, expect } from 'vitest';
import {
  ajustar,
  SECCIONES_PREDETERMINADAS,
  aColumnas,
  columnasGrilla,
  desdeColumnas,
  maximo,
  mover,
  plegarCarpetas,
  redimensionar,
} from './secciones';

/** The defaults without the folders column (folders not available), as the older tests below read them. */
const SIN_CARPETAS = { ...SECCIONES_PREDETERMINADAS, orden: ['lista', 'conversacion', 'panel'] };

describe('WhatsApp inbox sections', () => {
  it('defaults to folders, list, conversation and customer panel at 200, 320 and 340 px', () => {
    expect(SECCIONES_PREDETERMINADAS).toEqual({
      orden: ['carpetas', 'lista', 'conversacion', 'panel'],
      anchos: { lista: 320, panel: 340 },
      carpetasPlegada: false,
    });
    expect(columnasGrilla(SECCIONES_PREDETERMINADAS)).toBe('200px 320px minmax(0, 1fr) 340px');
  });

  it('builds the grid in the saved order; the conversation always takes the rest; folded folders are 52 px', () => {
    const s = { orden: ['panel', 'conversacion', 'lista', 'carpetas'], anchos: { lista: 360, panel: 420 }, carpetasPlegada: false };
    expect(columnasGrilla(s)).toBe('420px minmax(0, 1fr) 360px 200px');
    expect(columnasGrilla({ ...s, carpetasPlegada: true })).toBe('420px minmax(0, 1fr) 360px 52px');
  });

  it('round-trips through the saved layout and ignores what it does not know', () => {
    const s = { orden: ['conversacion', 'carpetas', 'lista', 'panel'], anchos: { lista: 300, panel: 400 }, carpetasPlegada: true };
    expect(desdeColumnas(aColumnas(s))).toEqual(s);
    expect(aColumnas(s)).toEqual({
      visibility: { carpetas: true, lista: true, conversacion: true, panel: true },
      order: ['conversacion', 'carpetas', 'lista', 'panel'],
      widths: { lista: 300, panel: 400 },
      plegados: ['carpetas'],
    });
    // Nothing saved, a broken order or an out-of-range width fall back to the defaults.
    expect(desdeColumnas(null)).toEqual(SECCIONES_PREDETERMINADAS);
    expect(desdeColumnas({ order: ['lista', 'lista', 'x'], widths: { lista: 9000 } })).toEqual({
      ...SECCIONES_PREDETERMINADAS,
      anchos: { lista: 560, panel: 340 },
    });
  });

  it('a layout saved before the folders column existed keeps its order and puts the folders first, unfolded', () => {
    expect(desdeColumnas({ order: ['panel', 'conversacion', 'lista'], widths: { lista: 300, panel: 400 } })).toEqual({
      orden: ['carpetas', 'panel', 'conversacion', 'lista'],
      anchos: { lista: 300, panel: 400 },
      carpetasPlegada: false,
    });
  });

  it('moves a section one place left or right, never past the ends', () => {
    const s = SECCIONES_PREDETERMINADAS;
    expect(mover(s, 'panel', -1).orden).toEqual(['carpetas', 'lista', 'panel', 'conversacion']);
    expect(mover(s, 'carpetas', 1).orden).toEqual(['lista', 'carpetas', 'conversacion', 'panel']);
    expect(mover(s, 'carpetas', -1)).toBe(s);
    expect(mover(s, 'panel', 1)).toBe(s);
  });

  it('moves among the sections shown: a section left out (no folders) is skipped', () => {
    const s = SECCIONES_PREDETERMINADAS;
    const visibles = ['lista', 'conversacion', 'panel'];
    expect(mover(s, 'conversacion', -1, visibles).orden).toEqual(['carpetas', 'conversacion', 'lista', 'panel']);
    expect(mover(s, 'lista', -1, visibles)).toBe(s);
  });

  it('folds and unfolds the folders column', () => {
    const s = SECCIONES_PREDETERMINADAS;
    expect(plegarCarpetas(s, true).carpetasPlegada).toBe(true);
    expect(plegarCarpetas(s, false)).toBe(s);
  });

  it('resizes the list and the panel within their limits; the conversation keeps at least 360 px', () => {
    const s = SIN_CARPETAS;
    expect(redimensionar(s, 'lista', 400, 1440).anchos.lista).toBe(400);
    expect(redimensionar(s, 'lista', 100, 1440).anchos.lista).toBe(240);
    expect(redimensionar(s, 'panel', 5000, 1440).anchos.panel).toBe(600);
    // 1000 px wide: 1000 - 340 (panel) - 360 (conversation) leaves 300 for the list.
    expect(redimensionar(s, 'lista', 500, 1000).anchos.lista).toBe(300);
    expect(redimensionar(s, 'conversacion', 500, 1440)).toBe(s);
    expect(redimensionar(s, 'carpetas', 500, 1440)).toBe(s);
    // The folders column takes its room too: 1200 - 200 - 340 - 360 leaves 300; folded, 52 px.
    expect(redimensionar(SECCIONES_PREDETERMINADAS, 'lista', 500, 1200).anchos.lista).toBe(300);
    expect(redimensionar({ ...SECCIONES_PREDETERMINADAS, carpetasPlegada: true }, 'lista', 500, 1200).anchos.lista).toBe(448);
  });

  it('what is painted always leaves the conversation 360 px: the panel gives way first, then the list', () => {
    const s = { ...SIN_CARPETAS, anchos: { lista: 560, panel: 600 } };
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
    // The folders column (200 px) counts: 1400 px leaves the panel 280 and the list 560.
    expect(ajustar({ ...s, orden: ['carpetas', ...s.orden] }, 1400).anchos).toEqual({ lista: 560, panel: 280 });
  });

  it('a hidden panel (no open chat) does not take room from the list', () => {
    const s = SIN_CARPETAS;
    const sinPanel = ['lista', 'conversacion'];
    // 800 px: with the panel shown, 800 - 340 - 360 leaves less than the list's minimum; without it, 440.
    expect(maximo(s, 'lista', 800)).toBe(240);
    expect(maximo(s, 'lista', 800, sinPanel)).toBe(440);
    expect(redimensionar(s, 'lista', 500, 800, sinPanel).anchos.lista).toBe(440);
    // Unknown page width: the section's own limit.
    expect(maximo(s, 'panel', Infinity)).toBe(600);
  });
});
