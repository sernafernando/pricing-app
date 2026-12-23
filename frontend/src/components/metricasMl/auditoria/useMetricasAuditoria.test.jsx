import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import useMetricasAuditoria from './useMetricasAuditoria';
import { publicacionesMlAPI } from '../../../services/api';

vi.mock('../../../services/api', () => ({
  publicacionesMlAPI: { items: vi.fn(), stockAudit: vi.fn() },
}));

let granted = new Set(['ml_metricas.ver', 'ml_metricas.ver_ganancia']);
vi.mock('../../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => granted.has(code) }),
}));

const NO_FILTERS = { marcas: [], categorias: [], subcategorias: [], pms: [] };
const BASE = { canal: 'ml', searchQuery: '', productFilters: NO_FILTERS, enabled: true };
const ROWS = { product_stock: 'anywhere', solo_con_ventas: true };

const setup = (props = {}) =>
  renderHook((current) => useMetricasAuditoria(current), { initialProps: { ...BASE, ...props } });

const lastParams = () => publicacionesMlAPI.stockAudit.mock.calls.at(-1)[0];

beforeEach(() => {
  granted = new Set(['ml_metricas.ver', 'ml_metricas.ver_ganancia']);
  publicacionesMlAPI.stockAudit.mockReset();
  publicacionesMlAPI.stockAudit.mockReturnValue(new Promise(() => {}));
});

describe('useMetricasAuditoria request (metricas-auditoria S1, S6)', () => {
  it('asks the audit at the brand level, by total value, page 1, without a canal for ML', async () => {
    setup();
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    expect(lastParams()).toEqual({ nivel: 'marca', orden: 'valor_total', dir: 'desc', limit: 50, offset: 0 });
  });

  it.each([
    ['fuera', 'fuera'],
    ['todo', 'todo'],
  ])('canal %s goes to the server as canal=%s (S1: only the sales columns change)', async (canal, sent) => {
    setup({ canal });
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    expect(lastParams().canal).toBe(sent);
  });

  it("carries Métricas' search and product filters", async () => {
    setup({
      searchQuery: ' mouse ',
      productFilters: { marcas: ['LOGI', 'HP'], categorias: ['Mouse'], subcategorias: ['12'], pms: ['7'] },
    });
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    expect(lastParams()).toMatchObject({ q: 'mouse', marcas: 'LOGI,HP', categorias: 'Mouse', subcategorias: '12', pms: '7' });
  });

  it("Métricas' row filters go to the server as given", async () => {
    setup({ rowParams: ROWS });
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    expect(lastParams()).toMatchObject(ROWS);
  });

  it('a find asks the whole list, with every filter and the sort, and answers its matches', async () => {
    const { result } = setup({ rowParams: ROWS, searchQuery: 'tv' });
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    publicacionesMlAPI.stockAudit.mockReturnValueOnce(Promise.resolve({ data: { find: { total: 1, matches: [] } } }));
    expect(await result.current.findRows('mouse')).toEqual({ total: 1, matches: [] });
    expect(lastParams()).toEqual({ ...result.current.exportParams, find: 'mouse' });
    expect(lastParams()).toMatchObject({ ...ROWS, q: 'tv' });
  });

  it('asks nothing while disabled', async () => {
    setup({ enabled: false });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(publicacionesMlAPI.stockAudit).not.toHaveBeenCalled();
  });

  it('a header click sorts by that column at its own direction, the same one flips, and goes back to page 1', async () => {
    const { result } = setup();
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    act(() => result.current.setPage(3));
    await waitFor(() => expect(lastParams().offset).toBe(100));
    act(() => result.current.setSort('ultima_venta'));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'ultima_venta', dir: 'asc', offset: 0 }));
    expect(result.current.sort).toEqual({ key: 'ultima_venta', dir: 'asc' });
    act(() => result.current.setSort('ultima_venta'));
    await waitFor(() => expect(lastParams()).toMatchObject({ orden: 'ultima_venta', dir: 'desc' }));
  });

  it('a margin sort without the margin permission falls back on the total value', async () => {
    granted = new Set(['ml_metricas.ver']);
    const { result } = setup();
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    act(() => result.current.setSort('markup'));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(lastParams()).toMatchObject({ orden: 'valor_total', dir: 'desc' });
  });

  it('new filters go back to page 1 and leave the drill; the level stays', async () => {
    const { result, rerender } = setup();
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    act(() => result.current.setDrill({ nivel: 'categoria', grupo_marca: 'LOGI' }));
    await waitFor(() => expect(lastParams()).toMatchObject({ nivel: 'categoria', grupo_marca: 'LOGI' }));
    act(() => result.current.setPage(2));
    await waitFor(() => expect(lastParams().offset).toBe(50));
    rerender({ ...BASE, canal: 'todo' });
    await waitFor(() => expect(lastParams().canal).toBe('todo'));
    expect(lastParams()).toMatchObject({ nivel: 'categoria', offset: 0 });
    expect(lastParams().grupo_marca).toBeUndefined();
  });
});

describe('useMetricasAuditoria cancellation (pubml-lentitud S3)', () => {
  it('a new list aborts the audit request the old one still has in flight', async () => {
    const { rerender } = setup();
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    const old = publicacionesMlAPI.stockAudit.mock.calls[0][1].signal;
    expect(old.aborted).toBe(false);
    rerender({ ...BASE, canal: 'fuera' });
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(2));
    expect(old.aborted).toBe(true);
    expect(publicacionesMlAPI.stockAudit.mock.calls[1][1].signal.aborted).toBe(false);
  });

  it('an old answer that lands anyway never replaces the new list', async () => {
    let settleOld;
    publicacionesMlAPI.stockAudit
      .mockReturnValueOnce(new Promise((resolve) => { settleOld = resolve; }))
      .mockResolvedValueOnce({ data: { rows: [{ key: 'new' }], total: 1 } });
    const { result, rerender } = setup();
    await waitFor(() => expect(publicacionesMlAPI.stockAudit).toHaveBeenCalledTimes(1));
    rerender({ ...BASE, canal: 'fuera' });
    await waitFor(() => expect(result.current.data?.total).toBe(1));
    settleOld({ data: { rows: [], total: 99 } });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(result.current.data.total).toBe(1);
  });
});
