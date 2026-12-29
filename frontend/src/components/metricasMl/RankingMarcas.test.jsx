/**
 * "Ranking de marcas" (owner 28/12: "que traiga todos los datos en una sola vista, que solo se pueda ordenar por el
 * otro tipo de dato"): every figure of each brand at once, asked with the board's own filters; the control only
 * changes the order, by sales by default. With sell out the big figure is c/ SO and the small one without it.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import RankingMarcas, { RANKING_URL } from './RankingMarcas';
import { rankingSort } from './rankingMarcas';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const ROWS = [
  { key: 'epson', title: 'Epson', operations: 5, units: 7, gross: 700, gross_sin_iva: 580, total_gauss: 120, markup_pct: 24, sell_in_out: { total_gauss: 150, markup_pct: 30 } },
  { key: 'lenovo', title: 'Lenovo', operations: 1, units: 5, gross: 500, total_gauss: 50, markup_pct: 12.5, sell_in_out: null },
  { key: 'tplink', title: 'TP-Link', operations: 2, units: 2, gross: 300, total_gauss: 30, markup_pct: 15, sell_in_out: null },
  { key: 'dewalt', title: 'DeWalt', operations: 1, units: 1, gross: 100, total_gauss: 10, markup_pct: 10, sell_in_out: null },
  { key: 'hp', title: 'HP', operations: 1, units: 1, gross: 90, total_gauss: 9, markup_pct: 11, sell_in_out: null },
];
const FILTROS = { date_from: '2026-09-01', date_to: '2026-09-30', marcas: 'Epson', canal: 'ml', group_by: 'product', dimension: 'marca' };

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: { rows: ROWS } });
});

const lastQuery = () => api.get.mock.calls.at(-1)[1].params;
const brand = (name) => screen.findByRole('row', { name: new RegExp(name) });
// A brand's figures by name, as read: "$ 700" with its plain spaces.
const figures = (row) =>
  Object.fromEntries([...row.querySelectorAll('[data-figure]')].map((cell) => [cell.dataset.figure, cell.querySelector('strong').textContent.replace(/\s/g, ' ')]));
const headers = () => screen.getAllByRole('columnheader').map((th) => th.textContent);
const sortedBy = () => screen.getAllByRole('columnheader').filter((th) => th.getAttribute('aria-sort')).map((th) => [th.textContent, th.getAttribute('aria-sort')]);

describe('RankingMarcas', () => {
  it('asks the brands by sales, over the board filters, and lists five in order', async () => {
    render(<RankingMarcas params={FILTROS} canSeeMargin />);
    await brand('Epson');
    expect(screen.getAllByRole('rowheader').map((th) => th.textContent)).toEqual(['Epson', 'Lenovo', 'TP-Link', 'DeWalt', 'HP']);
    expect(api.get).toHaveBeenCalledWith(RANKING_URL, expect.anything());
    const { group_by, dimension, ...rest } = FILTROS;
    void group_by, dimension;
    expect(lastQuery()).toEqual({ ...rest, sort: 'operations', sort_dir: 'desc', only_rows: true });
    expect(screen.getByRole('button', { name: 'Ventas' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('shows every figure of each brand at once, each with its name', async () => {
    render(<RankingMarcas params={FILTROS} canSeeMargin />);
    expect(figures(await brand('Epson'))).toEqual({ operations: '5', gross: '$ 700,00', units: '7', total_gauss: '$ 120,00', markup: '24,0%' });
    expect(figures(await brand('Lenovo'))).toEqual({ operations: '1', gross: '$ 500,00', units: '5', total_gauss: '$ 50,00', markup: '12,5%' });
    expect(headers()).toEqual(['Puesto', 'Marca', 'Ventas', 'Monto', 'Unidades', 'Ganancia', 'Markup']);
  });

  it('says the control is an order, and choosing one changes the order, not the figures', async () => {
    render(<RankingMarcas params={FILTROS} canSeeMargin />);
    const before = figures(await brand('Epson'));
    expect(screen.getByText('Ordenar por')).toBeInTheDocument();
    expect(sortedBy()).toEqual([['Ventas', 'descending']]);
    api.get.mockResolvedValue({ data: { rows: [ROWS[1], ROWS[0]] } });
    await userEvent.click(screen.getByRole('button', { name: 'Unidades' }));
    await waitFor(() => expect(lastQuery().sort).toBe('units'));
    await waitFor(() => expect(screen.getAllByRole('rowheader').map((th) => th.textContent)).toEqual(['Lenovo', 'Epson']));
    expect(figures(await brand('Epson'))).toEqual(before);
    expect(sortedBy()).toEqual([['Unidades', 'descending']]);
  });

  it('keeps the chosen order when a filter changes', async () => {
    const { rerender } = render(<RankingMarcas params={FILTROS} canSeeMargin />);
    await brand('Epson');
    await userEvent.click(screen.getByRole('button', { name: 'Markup' }));
    await waitFor(() => expect(lastQuery().sort).toBe('markup'));
    rerender(<RankingMarcas params={{ ...FILTROS, marcas: 'Lenovo' }} canSeeMargin />);
    await waitFor(() => expect(lastQuery()).toMatchObject({ marcas: 'Lenovo', sort: 'markup' }));
  });

  it('shows the money with or without VAT, and orders by the one shown', async () => {
    const { rerender } = render(<RankingMarcas params={FILTROS} canSeeMargin />);
    expect(figures(await brand('Epson')).gross).toBe('$ 700,00');
    await userEvent.click(screen.getByRole('button', { name: 'Monto' }));
    await waitFor(() => expect(lastQuery().sort).toBe('gross'));
    rerender(<RankingMarcas params={FILTROS} canSeeMargin sinIva />);
    await waitFor(() => expect(lastQuery().sort).toBe('gross_sin_iva'));
    expect(figures(await brand('Epson')).gross).toBe('$ 580,00');
  });

  it('with sell out shows ganancia and markup c/ SO big and without it small, and orders by the c/ SO figure', async () => {
    render(<RankingMarcas params={FILTROS} canSeeMargin conSellOut />);
    const epson = await brand('Epson');
    expect(figures(epson)).toMatchObject({ total_gauss: '$ 150,00', markup: '30,0%' });
    expect(within(epson).getByText(/Sin SO: \$\s120,00/)).toBeInTheDocument();
    expect(within(epson).getByText('Sin SO: 24,0%')).toBeInTheDocument();
    expect(within(await brand('Lenovo')).queryByText(/Sin SO/)).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Ganancia' }));
    await waitFor(() => expect(lastQuery().sort).toBe('total_gauss_sell'));
  });

  it('without the profit view neither shows nor offers ganancia and markup, even if the answer had them', async () => {
    render(<RankingMarcas params={FILTROS} conSellOut />);
    expect(Object.keys(figures(await brand('Epson')))).toEqual(['operations', 'gross', 'units']);
    expect(headers()).toEqual(['Puesto', 'Marca', 'Ventas', 'Monto', 'Unidades']);
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Ventas', 'Monto', 'Unidades']);
    expect(screen.queryByText(/Sin SO/)).toBeNull();
  });

  it('neither shows nor offers a figure the user cannot see on this channel', async () => {
    render(<RankingMarcas params={FILTROS} canSeeMargin ocultas={new Set(['markup'])} />);
    expect(Object.keys(figures(await brand('Epson')))).toEqual(['operations', 'gross', 'units', 'total_gauss']);
    expect(screen.getByRole('button', { name: 'Ganancia' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Markup' })).not.toBeInTheDocument();
  });

  it('marks an unknown figure, never leaves it blank', async () => {
    api.get.mockResolvedValue({ data: { rows: [{ ...ROWS[1], operations: undefined, total_gauss: null, markup_pct: null }] } });
    render(<RankingMarcas params={FILTROS} canSeeMargin conSellOut />);
    expect(figures(await brand('Lenovo'))).toMatchObject({ operations: '—', total_gauss: '—', markup: '—' });
  });

  it('says so when there are no brands', async () => {
    api.get.mockResolvedValue({ data: { rows: [] } });
    render(<RankingMarcas params={FILTROS} />);
    expect(await screen.findByText('No hay ventas de marcas con estos filtros.')).toBeInTheDocument();
    expect(screen.queryByRole('table')).toBeNull();
  });

  it('says so when the ranking cannot be read', async () => {
    api.get.mockRejectedValue(new Error('500'));
    render(<RankingMarcas params={FILTROS} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo traer el ranking.');
  });

  it('maps every metric to its sort', () => {
    expect(rankingSort('operations', { conSellOut: true, sinIva: true })).toBe('operations');
    expect(rankingSort('gross', { sinIva: true })).toBe('gross_sin_iva');
    expect(rankingSort('markup', { conSellOut: true })).toBe('markup_sell');
    expect(rankingSort('units', { conSellOut: true })).toBe('units');
  });
});
