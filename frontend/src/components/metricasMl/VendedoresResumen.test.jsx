/**
 * Ventas por fuera's "Resumen por vendedor" (vpf-vendedores-multi L1/L2): one row per salesperson from
 * `/ml-metricas/board/vendedores` under the page's own filters, sortable, with the total (the board's totals) as its
 * last row; customers counted once in the total; cost, Total Gauss and markup only when the backend sends them.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import VendedoresResumen from './VendedoresResumen';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const fila = (vendedor, extra) => ({
  vendedor,
  operaciones: 2,
  unidades: 3,
  clientes: 1,
  consumidor_final_operaciones: 0,
  ventas_sin_iva: 1000,
  ventas_con_iva: 1210,
  costo: 800,
  total_gauss: 200,
  markup_pct: 25,
  ...extra,
});
const RESPUESTA = {
  rows: [
    fila('Vendedora Uno', { ventas_con_iva: 5630, ventas_sin_iva: 5000, clientes: 1 }),
    fila('Vendedor Dos', { ventas_con_iva: 2815, ventas_sin_iva: 2500, clientes: 2, consumidor_final_operaciones: 3 }),
  ],
  total: fila(null, { operaciones: 4, unidades: 5, clientes: 2, ventas_con_iva: 8445, ventas_sin_iva: 7500 }),
};
const PARAMS = { canal: 'fuera', costo: 'costo_d', vendedores: 'Vendedora Uno,Vendedor Dos', marcas: 'MarcaDos' };

const rowsText = () =>
  screen
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[0].textContent);

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: RESPUESTA });
});

describe('VendedoresResumen', () => {
  it("asks the summary with the page's filters and shows one row per salesperson, the total last", async () => {
    render(<VendedoresResumen params={PARAMS} costo="costo_d" />);
    expect(await screen.findByRole('cell', { name: 'Vendedora Uno' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/ml-metricas/board/vendedores', { params: PARAMS, signal: expect.anything() });
    expect(rowsText()).toEqual(['Vendedora Uno', 'Vendedor Dos', 'Total']);
    const total = screen.getAllByRole('row').at(-1);
    expect(within(total).getByText('$ 7.500,00')).toBeInTheDocument();
    for (const header of ['Operaciones', 'Unidades', 'Clientes', 'Venta sin IVA', 'Costo (Costo D)', 'Total Gauss', 'Markup']) {
      expect(screen.getByRole('columnheader', { name: new RegExp(`^${header.replace(/[()]/g, '\\$&')}`) })).toBeInTheDocument();
    }
  });

  it('shows each figure by its own permission: with only the markup, no cost nor Total Gauss column', async () => {
    const soloMarkup = (row) => ({ ...row, costo: null, total_gauss: null });
    api.get.mockResolvedValue({ data: { rows: RESPUESTA.rows.map(soloMarkup), total: soloMarkup(RESPUESTA.total) } });
    render(<VendedoresResumen params={PARAMS} costo="costo_d" ocultas={new Set(['costo', 'total_gauss'])} />);
    expect(await screen.findByRole('columnheader', { name: /^Markup/ })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^Costo/ })).toBeNull();
    expect(screen.queryByRole('columnheader', { name: /^Total Gauss/ })).toBeNull();
  });

  it('a markup with no value (cost 0) keeps its column', async () => {
    const sinMarkup = (row) => ({ ...row, markup_pct: null });
    api.get.mockResolvedValue({ data: { rows: RESPUESTA.rows.map(sinMarkup), total: sinMarkup(RESPUESTA.total) } });
    render(<VendedoresResumen params={PARAMS} costo="costo_d" />);
    expect(await screen.findByRole('columnheader', { name: /^Markup/ })).toBeInTheDocument();
  });

  it("shows the Venta of the page's Con IVA switch: without VAT by default, with VAT while on", async () => {
    const { unmount } = render(<VendedoresResumen params={PARAMS} costo="costo_d" />);
    await screen.findByRole('cell', { name: 'Vendedora Uno' });
    expect(screen.getByRole('columnheader', { name: /^Venta sin IVA/ })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^Venta con IVA/ })).not.toBeInTheDocument();
    expect(within(screen.getAllByRole('row').at(-1)).getByText('$ 7.500,00')).toBeInTheDocument();
    unmount();
    render(<VendedoresResumen params={PARAMS} costo="costo_d" conIva />);
    await screen.findByRole('cell', { name: 'Vendedora Uno' });
    expect(screen.getByRole('columnheader', { name: /^Venta con IVA/ })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^Venta sin IVA/ })).not.toBeInTheDocument();
    expect(within(screen.getAllByRole('row').at(-1)).getByText('$ 8.445,00')).toBeInTheDocument();
  });

  it('sorts by any column, the total always last', async () => {
    render(<VendedoresResumen params={PARAMS} costo="costo" />);
    await screen.findByRole('cell', { name: 'Vendedora Uno' });
    expect(screen.getByRole('columnheader', { name: /^Costo \(Costo\)/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Clientes' }));
    expect(rowsText()).toEqual(['Vendedor Dos', 'Vendedora Uno', 'Total']);
    await userEvent.click(screen.getByRole('button', { name: 'Clientes' }));
    expect(rowsText()).toEqual(['Vendedora Uno', 'Vendedor Dos', 'Total']);
    await userEvent.click(screen.getByRole('button', { name: 'Vendedor' }));
    expect(rowsText()).toEqual(['Vendedor Dos', 'Vendedora Uno', 'Total']);
  });

  it('says how many documents went to consumidor final, which are not customers', async () => {
    render(<VendedoresResumen params={PARAMS} costo="costo_d" />);
    const dos = (await screen.findByRole('cell', { name: 'Vendedor Dos' })).closest('tr');
    expect(within(dos).getByTitle('Además 3 comprobantes a consumidor final (no cuentan como clientes)')).toHaveTextContent('2');
  });

  it('without the profit view (the backend sends no cost) shows no cost, Total Gauss nor markup column', async () => {
    const sin = (r) => ({ ...r, costo: null, total_gauss: null, markup_pct: null });
    api.get.mockResolvedValue({ data: { rows: RESPUESTA.rows.map(sin), total: sin(RESPUESTA.total) } });
    render(<VendedoresResumen params={PARAMS} costo="costo_d" />);
    await screen.findByRole('cell', { name: 'Vendedora Uno' });
    expect(screen.queryByRole('columnheader', { name: /Costo|Total Gauss|Markup/ })).toBeNull();
  });

  it('says when it could not load, and when there is nothing in the period', async () => {
    api.get.mockRejectedValueOnce(new Error('boom'));
    const { unmount } = render(<VendedoresResumen params={PARAMS} costo="costo_d" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar el resumen por vendedor');
    unmount();
    api.get.mockResolvedValue({ data: { rows: [], total: fila(null, { operaciones: 0 }) } });
    render(<VendedoresResumen params={PARAMS} costo="costo_d" />);
    expect(await screen.findByText('Sin ventas por fuera en el período')).toBeInTheDocument();
  });
});
