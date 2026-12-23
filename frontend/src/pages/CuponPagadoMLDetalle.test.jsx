/**
 * CuponPagadoMLDetalle: the sales behind a store's "Cupón pagado por ML" row (owner 22/12: "cómo hacemos para
 * identificarlo llegado el caso?"), per store, paginated, with the sales whose store is not known apart.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import CuponPagadoMLDetalle from './CuponPagadoMLDetalle';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));

const URL = '/ml-ads/cupones/pagados-ml';
const RANGE = { desde: '2026-12-01', hasta: '2026-12-31' };
const sale = (over) => ({
  order_id: 2000001,
  sold_at: '2026-12-06T15:00:00Z',
  tienda: 'Gauss',
  gross: 160000,
  units: 1,
  items: [{ item_id: 'MLA900', title: 'Router de prueba' }],
  ...over,
});
const answer = (over) => ({
  data: {
    ...RANGE,
    page: 1,
    page_size: 50,
    total: 1,
    stores: [
      { tienda: 'Gauss', orders: 1, gross: 160000 },
      { tienda: 'TP-Link', orders: 120, gross: 300000 },
      { tienda: null, orders: 2, gross: 100000 },
    ],
    sales: [sale()],
    ...over,
  },
});

const cells = () =>
  within(screen.getAllByRole('row')[1])
    .getAllByRole('cell')
    .map((c) => c.textContent);
const lastParams = () => api.get.mock.calls.at(-1)[1].params;

describe('CuponPagadoMLDetalle', () => {
  beforeEach(() => {
    api.get.mockReset();
    api.get.mockResolvedValue(answer());
  });

  it("lists the clicked store's sales: order, day, publication, store and gross", async () => {
    render(<CuponPagadoMLDetalle {...RANGE} tienda="Gauss" onClose={() => {}} />);

    expect(await screen.findByText('2000001')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith(URL, { params: { ...RANGE, page: 1, page_size: 50, tienda: 'Gauss' } });
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Orden',
      'Fecha',
      'Publicación',
      'Tienda',
      'Ventas brutas',
    ]);
    expect(cells()).toEqual(['2000001', '06/12 12:00', 'MLA900Router de prueba', 'Gauss', '$ 160.000,00']);
    expect(screen.getByRole('link', { name: 'MLA900' })).toHaveAttribute(
      'href',
      'https://articulo.mercadolibre.com.ar/MLA-900',
    );
    expect(screen.getByRole('button', { name: 'Gauss (1)' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('goes to the sales whose store is not known and says why they have none', async () => {
    render(<CuponPagadoMLDetalle {...RANGE} tienda="Gauss" onClose={() => {}} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Sin tienda (2)' }));

    await waitFor(() => expect(lastParams()).toEqual({ ...RANGE, page: 1, page_size: 50, sin_tienda: true }));
    expect(await screen.findByText(/No se pudo saber la tienda/)).toBeInTheDocument();
  });

  it('offers "Sin tienda" with zero sales, so it is clear there is none', async () => {
    api.get.mockResolvedValue(answer({ stores: [{ tienda: 'Gauss', orders: 1, gross: 160000 }] }));
    render(<CuponPagadoMLDetalle {...RANGE} tienda="Gauss" onClose={() => {}} />);

    expect(await screen.findByRole('button', { name: 'Sin tienda (0)' })).toBeInTheDocument();
  });

  it('opened from the "Sin tienda" row it asks for those sales', async () => {
    render(<CuponPagadoMLDetalle {...RANGE} tienda={null} onClose={() => {}} />);

    await screen.findByText('2000001');
    expect(lastParams()).toEqual({ ...RANGE, page: 1, page_size: 50, sin_tienda: true });
  });

  it('is paginated, and changing the store goes back to the first page', async () => {
    api.get.mockResolvedValue(answer({ total: 120 }));
    render(<CuponPagadoMLDetalle {...RANGE} tienda="TP-Link" onClose={() => {}} />);

    expect(await screen.findByText('1–50 de 120 ventas')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Anterior' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Siguiente' }));
    expect(lastParams()).toMatchObject({ page: 2, tienda: 'TP-Link' });
    expect(await screen.findByText('51–100 de 120 ventas')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Siguiente' })).toBeEnabled());
    await userEvent.click(screen.getByRole('button', { name: 'Siguiente' }));
    expect(await screen.findByText('101–120 de 120 ventas')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Anterior' })).toBeEnabled());
    expect(screen.getByRole('button', { name: 'Siguiente' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Gauss (1)' }));
    expect(lastParams()).toMatchObject({ page: 1, tienda: 'Gauss' });
  });

  it("a single store's view has no store names, switch nor column", async () => {
    api.get.mockResolvedValue(
      answer({ stores: [{ tienda: 'TP-Link', orders: 1, gross: 160000 }], sales: [sale({ tienda: 'TP-Link' })] }),
    );
    render(<CuponPagadoMLDetalle {...RANGE} tienda="TP-Link" sinTienda onClose={() => {}} />);

    expect(await screen.findByText('2000001')).toBeInTheDocument();
    expect(lastParams()).toEqual({ ...RANGE, page: 1, page_size: 50 });
    expect(document.body.textContent).not.toMatch(/TP/);
    expect(screen.queryByText(/Sin tienda/)).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Tienda' })).not.toBeInTheDocument();
  });

  it('shows the error when the sales cannot be read', async () => {
    api.get.mockRejectedValue(new Error('boom'));
    render(<CuponPagadoMLDetalle {...RANGE} tienda="Gauss" onClose={() => {}} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar las ventas');
  });
});
