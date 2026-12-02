/**
 * metricas-fuera-iva on a phone: Por fuera's cards follow the same default (sin IVA) and the same "Con IVA" button,
 * which lives in the filter sheet. ML keeps its "Facturado bruto" and has no button.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { FUERA_BOARD_RESPONSE, FUERA_SIN_IVA } from '../test/visual/metricasMlCanalFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';
import { formatCompactMoney } from '../components/metricasMl/mobile/phoneBoard';

vi.mock('../hooks/useIsPhone', () => ({ default: () => true }));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const LAYOUT_URL = '/ml-publications/layouts/metricas';

beforeEach(() => {
  seedTiendasOficiales();
  api.get.mockReset();
  api.put.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/ml-metricas/board') return Promise.resolve({ data: config?.params?.canal === 'fuera' ? FUERA_BOARD_RESPONSE : BOARD_RESPONSE });
    if (url === LAYOUT_URL) return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/usuarios/pms') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  api.put.mockImplementation((url, body) => Promise.resolve({ data: body }));
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});

afterAll(resetTiendasOficiales);

const kpi = (label) => screen.getByText(label).closest('div');
const renderAt = (search) => renderWithRouter(<MetricasML />, { initialEntries: [`/metricas-ml${search}`] });

describe('MetricasML phone: Por fuera with or without VAT', () => {
  it('shows Facturado sin IVA by default and the Con IVA button in the filter sheet turns it with VAT', async () => {
    const user = userEvent.setup();
    await renderAt('?canal=fuera');
    await screen.findByText(FUERA_BOARD_RESPONSE.rows[0].title);

    expect(within(kpi('Facturado sin IVA')).getByText(formatCompactMoney(FUERA_SIN_IVA.gross.value))).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Filtros/ }));
    const sheet = screen.getByRole('dialog', { name: 'Filtros' });
    await user.click(within(sheet).getByRole('switch', { name: 'Con IVA' }));

    expect(within(kpi('Facturado con IVA')).getByText(formatCompactMoney(FUERA_BOARD_RESPONSE.kpis.gross.value))).toBeInTheDocument();
    await waitFor(() => expect(api.put.mock.calls.filter(([url]) => url === LAYOUT_URL).at(-1)[1].columns.opciones).toEqual({ con_iva: true }));
  });

  it('ML keeps Facturado bruto and has no button', async () => {
    const user = userEvent.setup();
    await renderAt('');
    await screen.findByText(BOARD_RESPONSE.rows[0].title);

    expect(screen.getByText('Facturado bruto')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Filtros/ }));
    expect(within(screen.getByRole('dialog', { name: 'Filtros' })).queryByRole('switch', { name: 'Con IVA' })).toBeNull();
  });
});
