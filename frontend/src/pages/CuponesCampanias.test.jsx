/**
 * CuponesCampanias: the coupon campaigns of the range with ML's own columns (Ventas brutas, Unidades vendidas,
 * Cantidad de ventas, Presupuesto consumido, Retorno de inversión), grouped by store, with ML's cut time. Per store,
 * the sales outside every campaign are explicit rows and the store's total row is the Cupones tab's store row (owner
 * 21/12: "el desglose de campañas no cuadra con lo que dice por tienda en el mismo periodo").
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
  sections: [
    {
      tienda: 'Gauss',
      rows: [{ kind: 'campaign', campaign_id: -202610005, amount: 5189208.06, orders: 756, units: 844, gross: 148176179.4 }],
      total: { kind: 'total', campaign_id: null, amount: 5189208.06, orders: 756, units: 844, gross: 148176179.4 },
    },
    {
      tienda: 'TP-Link',
      rows: [
        { kind: 'campaign', campaign_id: 1, amount: 3376.8, orders: 1, units: 2, gross: 33768 },
        { kind: 'por_elegir', campaign_id: null, amount: 30000, orders: 3, units: 3, gross: 1200000 },
        { kind: 'devueltas', campaign_id: null, amount: 15000, orders: 2, units: 2, gross: 200000 },
        { kind: 'pagado_ml', campaign_id: null, amount: 0, orders: 1, units: 1, gross: 100000 },
      ],
      total: { kind: 'total', campaign_id: null, amount: 48376.8, orders: 7, units: 8, gross: 1533768 },
    },
  ],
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

  it('lists the sales outside every campaign as rows of their store, which add up to the store total', async () => {
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    const cells = (name) =>
      within(row(name))
        .getAllByRole('cell')
        .map((c) => c.textContent);
    expect(await screen.findByRole('cell', { name: 'Por elegir' })).toBeInTheDocument();
    expect(cells('Por elegir').slice(4, 8)).toEqual(['$ 1.200.000,00', '3', '3', '$ 30.000,00']);
    expect(cells('Devueltas o canceladas').slice(4, 8)).toEqual(['$ 200.000,00', '2', '2', '$ 15.000,00']);
    expect(cells('Cupón pagado por ML').slice(4, 8)).toEqual(['$ 100.000,00', '1', '1', '$ 0,00']);
    expect(cells('Total TP-Link').slice(4, 8)).toEqual(['$ 1.533.768,00', '8', '7', '$ 48.376,80']);
    expect(cells('Total Gauss').slice(4, 8)).toEqual(['$ 148.176.179,40', '844', '756', '$ 5.189.208,06']);
    expect(screen.queryByText(/fuera de las columnas/)).not.toBeInTheDocument();
  });

  it('says so when no campaign ran in the range', async () => {
    api.get.mockResolvedValue({
      data: { ...REPORT, campaigns: [], por_elegir_orders: 0, devueltas_orders: 0, sections: [] },
    });
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    expect(await screen.findByText('No hay campañas de cupón en el rango.')).toBeInTheDocument();
  });

  it('shows the error when the campaigns cannot be read', async () => {
    api.get.mockRejectedValue(new Error('boom'));
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar las campañas de cupón');
  });

  it('a TP-Link-only view has no store rows and no TP text (its store only)', async () => {
    api.get.mockResolvedValue({
      data: { ...REPORT, campaigns: [REPORT.campaigns[0]], sections: [REPORT.sections[1]] },
    });
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" sinTienda />);

    expect(await screen.findByRole('cell', { name: 'Recompra' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Por elegir' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Total' })).toBeInTheDocument();
    expect(screen.queryByText('TP-Link')).not.toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/TP/);
  });
});
