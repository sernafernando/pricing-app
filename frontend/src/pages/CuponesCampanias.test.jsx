/**
 * CuponesCampanias: the coupon campaigns of the range with ML's own columns (Ventas brutas, Unidades vendidas,
 * Cantidad de ventas, Presupuesto consumido, Retorno de inversión), grouped by store, with ML's cut time.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import CuponesCampanias from './CuponesCampanias';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));

const campaign = (over) => ({
  campaign_id: 1,
  ml_id: 'C-MLA1',
  name: 'Recompra',
  status: 'started',
  start_date: '2026-12-03T03:00:00Z',
  finish_date: '2027-01-01T02:59:59Z',
  percentage: 10,
  max_discount: 30000,
  min_purchase: 20000,
  synced_at: '2026-12-21T14:26:00Z',
  ml_used_coupons: 1,
  ml_consumed: 3376,
  our_orders: 1,
  our_amount: 3376.8,
  diff_orders: 0,
  diff_amount: 0.8,
  refunded_orders: 0,
  refunded_amount: 0,
  range_cuts_campaign: false,
  aportes: 0,
  net_amount: 3376.8,
  tienda: 'TP-Link',
  gross: 33768,
  units: 2,
  roi: 10,
  ...over,
});

const REPORT = {
  desde: '2026-12-01',
  hasta: '2026-12-31',
  synced_at: '2026-12-21T14:26:00Z',
  campaigns: [
    campaign(),
    campaign({
      campaign_id: -202610005,
      ml_id: 'SEED-202610005',
      name: 'CARRITO',
      tienda: 'Gauss',
      percentage: 5,
      ml_used_coupons: null,
      ml_consumed: null,
      gross: 148176179.4,
      units: 844,
      our_orders: 756,
      our_amount: 5189208.06,
      roi: 28.55,
    }),
  ],
  pending: [],
  por_elegir_orders: 3,
  sin_asignar_orders: 0,
  devueltas_orders: 2,
};

const row = (name) => screen.getByRole('cell', { name }).closest('tr');

describe('CuponesCampanias', () => {
  beforeEach(() => {
    api.get.mockReset();
    api.get.mockResolvedValue({ data: REPORT });
  });

  it("shows each campaign with ML's columns: 1 sale of 2 units is 2 units and 1 sale", async () => {
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    expect(await screen.findByRole('cell', { name: 'Recompra' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/ml-ads/cupones/campanias', {
      params: { desde: '2026-12-01', hasta: '2026-12-31' },
    });
    const headers = screen.getAllByRole('columnheader').map((h) => h.textContent);
    expect(headers).toEqual(
      expect.arrayContaining([
        'Ventas brutas',
        'Unidades vendidas',
        'Cantidad de ventas',
        'Presupuesto consumido',
        'Retorno de inversión',
      ]),
    );
    const cells = within(row('Recompra'))
      .getAllByRole('cell')
      .map((c) => c.textContent);
    expect(cells).toEqual([
      'Recompra',
      '03/12 – 31/12',
      '10%',
      '$ 20.000,00 / $ 30.000,00',
      '$ 33.768,00',
      '2',
      '1',
      '$ 3.376,80',
      '10,00x',
      '$ 3.376,00 · 1 cupón',
    ]);
  });

  it('groups the campaigns by store and shows ML’s cut time', async () => {
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    expect(await screen.findByRole('cell', { name: 'TP-Link' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Gauss' })).toBeInTheDocument();
    expect(screen.getByText('Corte de ML: 21/12 11:26')).toBeInTheDocument();
    expect(within(row('CARRITO')).getAllByRole('cell').at(-1)).toHaveTextContent('—');
  });

  it('says how many sales of the range wait outside the columns', async () => {
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    expect(
      await screen.findByText('Ventas con cupón del rango fuera de las columnas: 3 por elegir · 2 devueltas o canceladas.'),
    ).toBeInTheDocument();
  });

  it('says so when no campaign ran in the range', async () => {
    api.get.mockResolvedValue({ data: { ...REPORT, campaigns: [], por_elegir_orders: 0, devueltas_orders: 0 } });
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    expect(await screen.findByText('No hay campañas de cupón en el rango.')).toBeInTheDocument();
  });

  it('shows the error when the campaigns cannot be read', async () => {
    api.get.mockRejectedValue(new Error('boom'));
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar las campañas de cupón');
  });
});
