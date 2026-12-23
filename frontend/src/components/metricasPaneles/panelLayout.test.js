import { describe, expect, it } from 'vitest';
import { defaultLayout, fromColumns, move, reorder, toColumns, toggleFolded, toggleRemoved } from './panelLayout';

const IDS = ['filtros', 'kpis', 'tabla'];

describe('panelLayout (metricas-auditoria S7)', () => {
  it('starts with every panel shown and unfolded, in the screen order', () => {
    expect(defaultLayout(IDS)).toEqual({ orden: IDS, quitados: [], plegados: [] });
    expect(fromColumns(null, IDS)).toEqual(defaultLayout(IDS));
  });

  it('round-trips through the saved column layout', () => {
    const layout = { orden: ['tabla', 'filtros', 'kpis'], quitados: ['kpis'], plegados: ['filtros'] };
    expect(toColumns(layout)).toEqual({
      visibility: { tabla: true, filtros: true, kpis: false },
      order: ['tabla', 'filtros', 'kpis'],
      plegados: ['filtros'],
    });
    expect(fromColumns(toColumns(layout), IDS)).toEqual(layout);
  });

  it('drops panels the screen no longer has and places new ones after the saved ones', () => {
    const saved = { order: ['tabla', 'viejo', 'filtros'], visibility: { viejo: false }, plegados: ['viejo'] };
    expect(fromColumns(saved, IDS)).toEqual({ orden: ['tabla', 'filtros', 'kpis'], quitados: [], plegados: [] });
  });

  it('moves a panel past its shown neighbour, skipping removed and absent ones', () => {
    const layout = { orden: ['filtros', 'kpis', 'tabla'], quitados: ['kpis'], plegados: [] };
    expect(move(layout, 'tabla', -1).orden).toEqual(['tabla', 'kpis', 'filtros']);
    expect(move(layout, 'filtros', -1)).toBe(layout);
    expect(move(layout, 'tabla', 1)).toBe(layout);
    expect(move(defaultLayout(IDS), 'filtros', 1, ['filtros', 'tabla']).orden).toEqual(['tabla', 'kpis', 'filtros']);
  });

  it('folds, removes and reorders', () => {
    const layout = defaultLayout(IDS);
    expect(toggleFolded(toggleFolded(layout, 'kpis'), 'kpis').plegados).toEqual([]);
    expect(toggleRemoved(layout, 'kpis').quitados).toEqual(['kpis']);
    expect(reorder(layout, ['kpis', 'tabla', 'filtros']).orden).toEqual(['kpis', 'tabla', 'filtros']);
    // A panel the picker does not list (another view's) keeps its place.
    expect(reorder(layout, ['tabla', 'filtros']).orden).toEqual(['tabla', 'kpis', 'filtros']);
  });

  it('places a new panel under the one it names, wherever the user has it, and leaves a saved one alone', () => {
    const ids = ['filtros', 'kpis', 'ranking', 'tabla'];
    const after = { ranking: 'kpis' };
    expect(fromColumns({ order: ['tabla', 'kpis', 'filtros'] }, ids, after).orden).toEqual(['tabla', 'kpis', 'ranking', 'filtros']);
    const saved = { order: ['ranking', 'tabla', 'kpis', 'filtros'], visibility: { ranking: false } };
    expect(fromColumns(saved, ids, after)).toEqual({ orden: saved.order, quitados: ['ranking'], plegados: [] });
  });
});
