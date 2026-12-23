/**
 * metricas-auditoria S8 / S10: "Ranking de marcas" asks the brands' ranking with the board's own filters, by sales by
 * default, and the selector changes the metric; with sell out the big figure is c/ SO and the small one without it.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import RankingMarcas, { RANKING_URL } from './RankingMarcas';
import { rankingSort } from './rankingMarcas';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const ROWS = [
  { key: 'epson', title: 'Epson', operations: 5, units: 7, gross: 700, total_gauss: 120, markup_pct: 24, sell_in_out: { total_gauss: 150, markup_pct: 30 } },
  { key: 'lenovo', title: 'Lenovo', operations: 1, units: 5, gross: 500, total_gauss: 50, markup_pct: 12.5, sell_in_out: null },
  { key: 'tplink', title: 'TP-Link', units: 2, gross: 300, total_gauss: 30, markup_pct: 15, sell_in_out: null },
  { key: 'dewalt', title: 'DeWalt', units: 1, gross: 100, total_gauss: 10, markup_pct: 10, sell_in_out: null },
  { key: 'hp', title: 'HP', units: 1, gross: 90, total_gauss: 9, markup_pct: 11, sell_in_out: null },
];
const FILTROS = { date_from: '2026-09-01', date_to: '2026-09-30', marcas: 'Epson', canal: 'ml', group_by: 'product', dimension: 'marca' };

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: { rows: ROWS } });
});

const lastQuery = () => api.get.mock.calls.at(-1)[1].params;

describe('RankingMarcas', () => {
  it('ranks by sales (operations) by default, over the board filters, and lists five brands in order', async () => {
    render(<RankingMarcas params={FILTROS} canSeeMargin />);
    const items = await screen.findAllByRole('listitem');
    expect(items.map((li) => within(li).getByTitle(/./).textContent)).toEqual(['Epson', 'Lenovo', 'TP-Link', 'DeWalt', 'HP']);
    expect(api.get).toHaveBeenCalledWith(RANKING_URL, expect.anything());
    const { group_by, dimension, ...rest } = FILTROS;
    void group_by, dimension;
    expect(lastQuery()).toEqual({ ...rest, sort: 'operations', sort_dir: 'desc' });
    expect(screen.getByRole('button', { name: 'Ventas' })).toHaveAttribute('aria-pressed', 'true');
    // Owner: "el ranking de marcas en 'ventas' tiene el total de plata de las ventas no la cantidad de ventas".
    expect(within(items[0]).getByText('5')).toBeInTheDocument();
    expect(within(items[0]).queryByText(/\$/)).not.toBeInTheDocument();
  });

  it('keeps the money as Monto, with or without VAT', async () => {
    const { rerender } = render(<RankingMarcas params={FILTROS} canSeeMargin />);
    await screen.findAllByRole('listitem');
    await userEvent.click(screen.getByRole('button', { name: 'Monto' }));
    await waitFor(() => expect(lastQuery().sort).toBe('gross'));
    expect(within(screen.getAllByRole('listitem')[0]).getByText('$ 700', { exact: false })).toHaveAttribute('data-money');
    rerender(<RankingMarcas params={FILTROS} canSeeMargin sinIva />);
    await waitFor(() => expect(lastQuery().sort).toBe('gross_sin_iva'));
  });

  it('asks again with the chosen metric and follows a filter change', async () => {
    const { rerender } = render(<RankingMarcas params={FILTROS} canSeeMargin />);
    await screen.findAllByRole('listitem');
    await userEvent.click(screen.getByRole('button', { name: 'Unidades' }));
    await waitFor(() => expect(lastQuery().sort).toBe('units'));
    await userEvent.click(screen.getByRole('button', { name: 'Markup' }));
    await waitFor(() => expect(lastQuery().sort).toBe('markup'));
    rerender(<RankingMarcas params={{ ...FILTROS, marcas: 'Lenovo' }} canSeeMargin />);
    await waitFor(() => expect(lastQuery()).toMatchObject({ marcas: 'Lenovo', sort: 'markup' }));
  });

  it('shows ganancia c/ SO big and without it small, and ranks by the c/ SO figure', async () => {
    render(<RankingMarcas params={FILTROS} canSeeMargin conSellOut />);
    await screen.findAllByRole('listitem');
    await userEvent.click(screen.getByRole('button', { name: 'Ganancia' }));
    await waitFor(() => expect(lastQuery().sort).toBe('total_gauss_sell'));
    const epson = screen.getAllByRole('listitem')[0];
    expect(within(epson).getByText('$ 150', { exact: false })).toHaveAttribute('data-money');
    expect(within(epson).getByText(/Sin SO: \$ 120/)).toBeInTheDocument();
  });

  it('without the profit view offers only sales, money and units', async () => {
    render(<RankingMarcas params={FILTROS} />);
    await screen.findAllByRole('listitem');
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Ventas', 'Monto', 'Unidades']);
    expect(screen.queryByRole('button', { name: 'Ganancia' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Markup' })).not.toBeInTheDocument();
  });

  it('does not offer a figure the user cannot see on this channel', async () => {
    render(<RankingMarcas params={FILTROS} canSeeMargin ocultas={new Set(['markup'])} />);
    await screen.findAllByRole('listitem');
    expect(screen.getByRole('button', { name: 'Ganancia' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Markup' })).not.toBeInTheDocument();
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
