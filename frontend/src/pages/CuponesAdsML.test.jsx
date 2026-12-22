/**
 * CuponesAdsML: the Cupones tab of ML Ads — coupon spend report (`GET /ml-ads/cupones`) with date range,
 * grouping, totals and client-side CSV.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import CuponesAdsML from './CuponesAdsML';
import api from '../services/api';

const REPORT = {
  desde: '2026-12-01',
  hasta: '2026-12-03',
  agrupar: 'cupon',
  amount_seller: 15.5,
  amount_total: 37,
  ventas: 2,
  unidades: 3,
  grupos: [
    {
      key: '100',
      label: 'Cupón #100',
      amount_seller: 15.5,
      amount_total: 30,
      ventas: 2,
      unidades: 2,
    },
    {
      key: '200',
      label: 'Cupón #200',
      amount_seller: 0,
      amount_total: 7,
      ventas: 1,
      unidades: 1,
    },
  ],
};

const permisosDenegados = new Set();
// The explicit permission list (`tplink.solo` is opt-in and read from it, see tpMode).
const permisosLista = [];
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: permisosLista,
    tienePermiso: (codigo) => !permisosDenegados.has(codigo),
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));

const iso = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

describe('CuponesAdsML', () => {
  beforeEach(() => {
    permisosDenegados.clear();
    permisosLista.length = 0;
    api.get.mockReset();
    api.get.mockResolvedValue({ data: REPORT });
  });

  it('asks the cupones report from the first of the month to today, grouped by cupon', async () => {
    const today = new Date();
    render(<CuponesAdsML />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(api.get).toHaveBeenCalledWith('/ml-ads/cupones', {
      params: {
        desde: iso(new Date(today.getFullYear(), today.getMonth(), 1)),
        hasta: iso(today),
        agrupar: 'cupon',
      },
    });
  });

  it('shows totals and each group', async () => {
    render(<CuponesAdsML />);
    expect(await screen.findByText('Cupón #100')).toBeInTheDocument();
    expect(screen.getByText('Cupón #200')).toBeInTheDocument();
    expect(screen.getAllByText('$ 15,50').length).toBeGreaterThan(0);
    expect(screen.getByRole('columnheader', { name: 'Cupón' })).toBeInTheDocument();
  });

  it('changing the grouping asks again with agrupar', async () => {
    const user = userEvent.setup();
    render(<CuponesAdsML />);
    await screen.findByText('Cupón #100');
    await user.click(screen.getByRole('button', { name: 'Tienda' }));
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith(
        '/ml-ads/cupones',
        expect.objectContaining({ params: expect.objectContaining({ agrupar: 'tienda' }) }),
      ),
    );
  });

  it('an inverted range asks for nothing and shows the alert', async () => {
    render(<CuponesAdsML />);
    await screen.findByText('Cupón #100');
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2099-01-01' } });
    expect(screen.getByRole('alert')).toHaveTextContent('Elegí un rango válido');
    expect(screen.queryByText('Cupón #100')).not.toBeInTheDocument();
  });

  it('without the coupons permission it shows the permission alert and asks for nothing', () => {
    permisosDenegados.add('ml_ads.ver_cupones');
    render(<CuponesAdsML />);
    expect(screen.getByRole('alert')).toHaveTextContent('permiso para ver los cupones');
    expect(api.get).not.toHaveBeenCalled();
  });

  it('opens with the coupons permission alone, without ver_ganancia (owner 21/12: "tp-link no carga nada")', async () => {
    permisosDenegados.add('ml_metricas.ver_ganancia');
    render(<CuponesAdsML />);
    expect(await screen.findByText('Cupón #100')).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/ml-ads/cupones', expect.anything());
  });

  it('a TP-Link-only user has no Tienda grouping (one store only)', async () => {
    permisosLista.push('tplink.solo');
    render(<CuponesAdsML />);
    await screen.findByText('Cupón #100');
    expect(screen.queryByRole('button', { name: 'Tienda' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Campaña' })).toBeInTheDocument();
  });
});
