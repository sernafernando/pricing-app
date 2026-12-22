/**
 * CuponesCampanias: the coupon campaigns of the range with ML's own columns (Ventas brutas, Unidades vendidas,
 * Cantidad de ventas, Presupuesto consumido, Retorno de inversión), grouped by store, with ML's cut time. Per store,
 * the sales outside every campaign are explicit rows and the store's total row is the Cupones tab's store row (owner
 * 21/12: "el desglose de campañas no cuadra con lo que dice por tienda en el mismo periodo").
 *
 * Coupon aportes (owner 21/12, mirror of ML Ads): each campaign shows its Aportes and Neto and, with
 * `ml_metricas.gestionar_aportes_ads`, a "Cargar aporte" button that opens the aporte form on that campaign. The lines
 * the oldest-campaign rule decided and those with no campaign are listed under "Elegir campaña" for a manual pick
 * (`POST /ml-ads/cupones/asignaciones`).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import CuponesCampanias from './CuponesCampanias';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const denied = new Set();
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (codigo) => !denied.has(codigo), cargandoPermisos: false }),
}));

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
  aportes: 1000,
  net_amount: 2376.8,
  tienda: 'TP-Link',
  seller_id: 111,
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
      aportes: 0,
      net_amount: 5189208.06,
      seller_id: 222,
      gross: 148176179.4,
      units: 844,
      our_orders: 756,
      our_amount: 5189208.06,
      roi: 28.55,
    }),
  ],
  pending: [
    {
      order_id: 2000001,
      detail_index: 0,
      item_index: 0,
      item_id: 'MLA1',
      sold_at: '2026-12-06T15:00:00Z',
      amount_seller: 30000,
      how: 'oldest',
      campaign_id: 1,
      candidates: [1, 7],
    },
    {
      order_id: 2000002,
      detail_index: 0,
      item_index: 0,
      item_id: 'MLA2',
      sold_at: '2026-12-07T15:00:00Z',
      amount_seller: 7000,
      how: 'none',
      campaign_id: null,
      candidates: [],
    },
  ],
  por_regla_orders: 1,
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
        { kind: 'sin_asignar', campaign_id: null, amount: 30000, orders: 3, units: 3, gross: 1200000 },
        { kind: 'devueltas', campaign_id: null, amount: 15000, orders: 2, units: 2, gross: 200000 },
        { kind: 'pagado_ml', campaign_id: null, amount: 0, orders: 1, units: 1, gross: 100000 },
      ],
      total: { kind: 'total', campaign_id: null, amount: 48376.8, orders: 7, units: 8, gross: 1533768 },
    },
  ],
};

// A row of the campaigns table ("Elegir campaña" below it has cells of its own, "Sin asignar" among them).
const campaignsTable = () => screen.getAllByRole('table')[0];
const row = (name) => within(campaignsTable()).getByRole('cell', { name }).closest('tr');

describe('CuponesCampanias', () => {
  beforeEach(() => {
    api.get.mockReset();
    api.post.mockReset();
    denied.clear();
    api.get.mockResolvedValue({ data: REPORT });
    api.post.mockResolvedValue({ data: { how: 'manual', campaign_id: 7 } });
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
      '$ 1.000,00',
      '$ 2.376,80',
      'Cargar aporte',
    ]);
  });

  it('groups the campaigns by store and shows ML’s cut time', async () => {
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    expect(await screen.findByRole('cell', { name: 'TP-Link' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Gauss' })).toBeInTheDocument();
    expect(screen.getByText('Corte de ML: 21/12 11:26')).toBeInTheDocument();
    // "Según ML": a seeded campaign was never read from ML.
    expect(within(row('CARRITO')).getAllByRole('cell')[9]).toHaveTextContent('—');
  });

  it('lists the sales outside every campaign as rows of their store, which add up to the store total', async () => {
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);

    const cells = (name) =>
      within(row(name))
        .getAllByRole('cell')
        .map((c) => c.textContent);
    await screen.findByRole('cell', { name: 'Recompra' });
    expect(row('Sin asignar')).toBeInTheDocument();
    expect(within(campaignsTable()).queryByRole('cell', { name: 'Por elegir' })).not.toBeInTheDocument();
    expect(cells('Sin asignar').slice(4, 8)).toEqual(['$ 1.200.000,00', '3', '3', '$ 30.000,00']);
    expect(cells('Devueltas o canceladas').slice(4, 8)).toEqual(['$ 200.000,00', '2', '2', '$ 15.000,00']);
    expect(cells('Cupón pagado por ML').slice(4, 8)).toEqual(['$ 100.000,00', '1', '1', '$ 0,00']);
    expect(cells('Total TP-Link').slice(4, 8)).toEqual(['$ 1.533.768,00', '8', '7', '$ 48.376,80']);
    expect(cells('Total Gauss').slice(4, 8)).toEqual(['$ 148.176.179,40', '844', '756', '$ 5.189.208,06']);
    expect(screen.queryByText(/fuera de las columnas/)).not.toBeInTheDocument();
  });

  it('says so when no campaign ran in the range', async () => {
    api.get.mockResolvedValue({
      data: { ...REPORT, campaigns: [], pending: [], por_regla_orders: 0, devueltas_orders: 0, sections: [] },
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
    expect(within(campaignsTable()).getByRole('cell', { name: 'Sin asignar' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cargar aporte' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Asignar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Aportes' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Neto' })).not.toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Total' })).toBeInTheDocument();
    expect(screen.queryByText('TP-Link')).not.toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/TP/);
  });

  it('opens the aporte form on the campaign, channel Cupón and its seller', async () => {
    const user = userEvent.setup();
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);
    await screen.findByRole('cell', { name: 'Recompra' });

    await user.click(within(row('Recompra')).getByRole('button', { name: 'Cargar aporte' }));
    const form = screen.getByRole('button', { name: 'Guardar aporte' }).closest('.modal-tesla');
    expect(within(form).getByRole('button', { name: 'Cupón' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(form).getByLabelText('Campaña de cupón')).toHaveValue('111-1');
    expect(within(form).getByLabelText('Campaña de cupón')).toBeDisabled();
  });

  it('hides "Cargar aporte" and the pick without the aportes permission', async () => {
    denied.add('ml_metricas.gestionar_aportes_ads');
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);
    await screen.findByRole('cell', { name: 'Recompra' });

    expect(screen.queryByRole('button', { name: 'Cargar aporte' })).not.toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '2000001' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Asignar' })).not.toBeInTheDocument();
  });

  it('after a reload a line still listed shows the campaign the reload gave it', async () => {
    const user = userEvent.setup();
    const moved = { ...REPORT, pending: [{ ...REPORT.pending[0], campaign_id: 7 }, REPORT.pending[1]] };
    api.get.mockResolvedValueOnce({ data: REPORT }).mockResolvedValue({ data: moved });
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);
    const picks = await screen.findByRole('region', { name: 'Elegir campaña' });

    const none = within(picks).getByRole('cell', { name: '2000002' }).closest('tr');
    await user.click(within(none).getByRole('button', { name: 'Asignar' }));
    const ruled = () => within(picks).getByRole('cell', { name: '2000001' }).closest('tr');
    await waitFor(() => expect(within(ruled()).getByText('Campaña 7 (la más antigua)')).toBeInTheDocument());
    expect(within(ruled()).getByRole('combobox', { name: 'Campaña de la orden 2000001' })).toHaveValue('7');
  });

  it('lists the lines to pick with the campaign the rule gave them, and records a pick', async () => {
    const user = userEvent.setup();
    render(<CuponesCampanias desde="2026-12-01" hasta="2026-12-31" />);
    const picks = await screen.findByRole('region', { name: 'Elegir campaña' });

    const ruled = within(picks).getByRole('cell', { name: '2000001' }).closest('tr');
    expect(within(ruled).getByText('Recompra (la más antigua)')).toBeInTheDocument();
    const select = within(ruled).getByRole('combobox', { name: 'Campaña de la orden 2000001' });
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Recompra', 'Campaña 7']);
    const none = within(picks).getByRole('cell', { name: '2000002' }).closest('tr');
    expect(within(none).getByText('Sin asignar')).toBeInTheDocument();

    await user.selectOptions(select, 'Campaña 7');
    await user.click(within(ruled).getByRole('button', { name: 'Asignar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/ml-ads/cupones/asignaciones', {
        order_id: 2000001,
        detail_index: 0,
        item_index: 0,
        campaign_id: 7,
      }),
    );
    await waitFor(() => expect(api.get.mock.calls.filter(([url]) => url === '/ml-ads/cupones/campanias')).toHaveLength(2));
  });
});
