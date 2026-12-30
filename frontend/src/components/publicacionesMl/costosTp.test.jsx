/** "Costos TP": what a cell, a request and the promotions show and ask with the tick on, and that off changes nothing. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, renderHook, screen, waitFor } from '@testing-library/react';
import { NodeSisoMarkup } from './NodeCells';
import CostoTpCell from './CostoTpCell';
import MarkupCell, { SisoMarkupCell } from './MarkupCell';
import SellInOutMarkupExtra from '../promociones/SellInOutMarkupExtra';
import { sellInOutText } from '../promociones/sellInOutMarkup';
import { SellInOutMarkupLine } from './panel/sellInOutFigures';
import { CostosTpContext, markupSobre } from './costosTp';
import { resolverParams } from './bulkParams';
import { buildGroupsParams, buildLeafParams } from './groupNodes';
import { useVariations } from './useVariations';
import { buildItemsParams, buildKpiParams, buildProductsParams, usePublicacionesMLFilters } from '../../hooks/usePublicacionesMLFilters';
import { publicacionesMlAPI } from '../../services/api';
import { MemoryRouter } from 'react-router-dom';

vi.mock('../../services/api', () => ({ default: {}, publicacionesMlAPI: { variations: vi.fn() } }));

const OK = { estado: 'ok', amount: 10.2, currency: 'USD', tipo_cambio: 1520, costo_ars: 15504, es_lista_gbp: true };
const filtersOf = (url, canSeeMargin = true) =>
  renderHook(() => usePublicacionesMLFilters({ canSeeMargin }), {
    wrapper: ({ children }) => <MemoryRouter initialEntries={[url]}>{children}</MemoryRouter>,
  }).result.current.filters;

describe('CostoTpCell', () => {
  it('shows the cost in its own currency, its pesos on hover and GBP as its origin', () => {
    render(<CostoTpCell costoTp={OK} />);
    expect(screen.getByText('USD 10,20')).toHaveAttribute('title', 'En pesos: $ 15.504,00 (dólar $ 1.520,00)');
    expect(screen.getByText('lista GBP')).toBeInTheDocument();
  });

  it.each([
    [undefined, '—'],
    [{ estado: 'sin_costo' }, 'sin costo TP'],
    [{ estado: 'por_variacion' }, 'por variación'],
    [{ estado: 'no_leido' }, '—'],
    [{ estado: 'sin_producto' }, '—'],
  ])('%o reads "%s"', (costoTp, text) => {
    const { container } = render(<CostoTpCell costoTp={costoTp} />);
    expect(container).toHaveTextContent(new RegExp(`^${text}$`));
  });
});

describe('the markup and the cost it is over', () => {
  it('names the cost only with the tick on', () => {
    expect([markupSobre(false, OK), markupSobre(true, OK), markupSobre(true, undefined)]).toEqual([null, 's/ Costo TP', 's/ Costo SI']);
  });

  it('a TP product without Costo TP has no markup and says why', () => {
    const { container } = render(<MarkupCell markup={{ min: null, max: null, reason: 'sin_costo_tp' }} sobre="s/ Costo TP" />);
    expect(container).toHaveTextContent('—sin costo TP');
    expect(container).not.toHaveTextContent('s/ Costo TP');
  });
});

describe('the markup with sell out where there is none', () => {
  const withTick = (tick, node) => render(<CostosTpContext.Provider value={tick}>{node}</CostosTpContext.Provider>).container;
  const siso = (applies) => ({ min: 53.28, max: 53.28, worst: 53.28, pending: 0, applies });

  it.each([
    [true, false, 'sin sell out'],
    [true, true, '53,3%s/ Costo TP'],
    [false, false, '53,3%s/ Costo TP'], // tick off: the cell of always
  ])('table: tick %s, applies %s reads "%s"', (tick, applies, text) => {
    expect(withTick(tick, <SisoMarkupCell siso={siso(applies)} sobre="s/ Costo TP" />)).toHaveTextContent(new RegExp(`^${text}$`));
  });

  it('group: "sin sell out" only when none of its publications has one, and no claim over a mix', () => {
    const cell = (applies) => withTick(true, <NodeSisoMarkup node={{ markupSiso: { min: 10, max: 20, applies } }} />);
    expect(cell(false)).toHaveTextContent(/^sin sell out$/);
    const mixed = cell(true);
    expect(mixed).toHaveTextContent(/10,0% .+ 20,0%/);
    expect(mixed.querySelector('[title]')).toBeNull();
  });

  it.each([
    [true, 'sin sell out'],
    [false, ''],
  ])('panel header: tick %s reads "%s"', (tick, text) => {
    expect(withTick(tick, <SellInOutMarkupLine sellInOut={null} />).textContent).toBe(text);
  });

  it.each([
    [{ value: 60.1, estado: 'ok' }, 'c/ SO 60.1%'],
    [{ value: null, estado: 'sin_sell_out' }, 'sin sell out'],
    [{ value: null, estado: 'pendiente' }, 'c/ SO Pendiente'],
    [{ value: null }, ''],
  ])('promo: %o reads "%s"', (props, text) => {
    expect(render(<SellInOutMarkupExtra {...props} />).container.textContent).toBe(text);
    expect(sellInOutText(props.value, undefined, props.estado)).toBe(text && ` · ${text}`);
  });
});

describe('the requests', () => {
  const on = filtersOf('/x?costos_tp=1&markup_neg=1');
  const off = filtersOf('/x?markup_neg=1');

  it('the list, the bulk set and the tree carry the tick', () => {
    expect(buildItemsParams(on, 50, { canSeeMargin: true }).costos_tp).toBe(true);
    expect(resolverParams(on, true).costos_tp).toBe(true);
    expect(buildGroupsParams(on, { path: [], familias: false, dimension: 'marca', offset: 0 }).costos_tp).toBe(true);
    expect(buildLeafParams(on, { params: {} }, 0).costos_tp).toBe(true);
  });

  it('what has no markup of its own does not, and nothing does while it is off', () => {
    expect(buildKpiParams(on, '30d')).not.toHaveProperty('costos_tp');
    expect(buildProductsParams(on, 50, { canSeeMargin: true })).not.toHaveProperty('costos_tp');
    expect(buildItemsParams(off, 50, { canSeeMargin: true })).not.toHaveProperty('costos_tp');
    expect(buildLeafParams(off, { params: {} }, 0)).not.toHaveProperty('costos_tp');
  });

  it('a link with it is ignored without the profit permission', () => {
    expect(filtersOf('/x?costos_tp=1', false).costos_tp).toBe('');
  });

  describe('the variations', () => {
    beforeEach(() => publicacionesMlAPI.variations.mockReset().mockResolvedValue({ data: { variations: [] } }));

    it.each([
      [true, ['MLA1', { costos_tp: true }]],
      [false, ['MLA1']],
    ])('tick %s', async (tick, args) => {
      renderHook(() => useVariations('MLA1', 0), {
        wrapper: ({ children }) => <CostosTpContext.Provider value={tick}>{children}</CostosTpContext.Provider>,
      });
      await waitFor(() => expect(publicacionesMlAPI.variations).toHaveBeenCalledTimes(1));
      expect(publicacionesMlAPI.variations.mock.calls[0]).toEqual(args);
    });
  });
});
