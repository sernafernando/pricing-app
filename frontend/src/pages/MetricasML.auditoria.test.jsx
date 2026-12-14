/**
 * metricas-auditoria S1-S6 on Métricas ML: with `ml_publicaciones.ver_auditoria_stock` the board carries the stock
 * audit's panels (Valor stock, Auditoría de stock), fed by Métricas' own search, product filters, channel and the
 * "Ocultar sin stock" filter; without it, neither panel nor that filter, and the audit asks nothing.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api from '../services/api';
import useMetricasAuditoria from '../components/metricasMl/auditoria/useMetricasAuditoria';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { stockAuditResponse } from '../test/visual/stockAuditFixtures';

// The audit's own requests are `useMetricasAuditoria`'s tests (Auditoria.test.jsx): here, what the board hands it.
vi.mock('../components/metricasMl/auditoria/useMetricasAuditoria', () => ({
  AUDIT_PAGE_SIZE: 50,
  default: vi.fn(),
}));
const fakeAudit = () => ({
  data: stockAuditResponse(),
  rows: [],
  loading: false,
  error: null,
  total: 3,
  toggle: () => {},
  loadMore: () => {},
  reload: () => {},
  sort: { key: 'valor_total', dir: 'desc' },
  setSort: () => {},
  setSortTo: () => {},
  page: 1,
  setPage: () => {},
  nivel: 'marca',
  setNivel: () => {},
  drill: { grupo_marca: '', grupo_categoria: '' },
  setDrill: () => {},
  exportParams: {},
  canSeeSales: true,
  canSeeMargin: true,
});

const AUDIT = 'ml_publicaciones.ver_auditoria_stock';
const perms = vi.hoisted(() => ({ audit: true, metricas: true }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso: (code) => (code === 'ml_publicaciones.ver_auditoria_stock' ? perms.audit : perms.metricas),
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

const PRODUCTO = 'Impresora Multifunción Epson EcoTank L3250 Color Negro';
const panels = () => [...document.querySelectorAll('[data-panel]')].map((el) => el.dataset.panel);
const lastAudit = () => useMetricasAuditoria.mock.calls.at(-1)[0];

beforeEach(() => {
  perms.audit = true;
  perms.metricas = true;
  api.get.mockReset();
  api.put.mockReset();
  api.put.mockResolvedValue({ data: {} });
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-metricas/board' ? BOARD_RESPONSE : {} }));
  useMetricasAuditoria.mockReset();
  useMetricasAuditoria.mockImplementation(fakeAudit);
});

describe('the stock audit on Métricas ML', () => {
  it(`with ${AUDIT}: the Valor stock and Auditoría de stock panels, the audit at the Marca level`, async () => {
    renderWithRouter(<MetricasML />);
    await screen.findByText(PRODUCTO);
    await waitFor(() => expect(panels()).toEqual(expect.arrayContaining(['auditoria_valor', 'auditoria'])));
    expect(await screen.findByRole('region', { name: 'Valor stock' })).toBeInTheDocument();
    expect(await screen.findByRole('table', { name: 'Auditoría de stock' })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Ocultar sin stock' })).toBeInTheDocument();
    expect(lastAudit()).toMatchObject({ canal: 'ml', ocultarSinStock: false, enabled: true });
  });

  it(`without ${AUDIT}: no audit panel and no audit request`, async () => {
    perms.audit = false;
    renderWithRouter(<MetricasML />);
    await screen.findByText(PRODUCTO);
    expect(panels()).not.toContain('auditoria');
    expect(panels()).not.toContain('auditoria_valor');
    expect(lastAudit().enabled).toBe(false);
    expect(screen.queryByRole('switch', { name: 'Ocultar sin stock' })).not.toBeInTheDocument();
  });

  it('with both audit panels folded, the audit is not asked (the server builds it whole)', async () => {
    renderWithRouter(<MetricasML />);
    await screen.findByText(PRODUCTO);
    expect(lastAudit().enabled).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: 'Ocultar Valor stock' }));
    expect(lastAudit().enabled).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: 'Ocultar Auditoría de stock' }));
    await waitFor(() => expect(lastAudit().enabled).toBe(false));
  });

  it('with only the audit permission: the audit panels and no board (it was a Publicaciones ML view)', async () => {
    perms.metricas = false;
    renderWithRouter(<MetricasML />);
    expect(await screen.findByRole('switch', { name: 'Ocultar sin stock' })).toBeInTheDocument();
    expect(screen.queryByText('No tenés permiso para ver Métricas.')).toBeNull();
    expect(screen.queryByText(PRODUCTO)).toBeNull();
    expect(lastAudit()).toMatchObject({ canal: 'ml', enabled: true });
    expect(api.get.mock.calls.some(([url]) => url === '/ml-metricas/board')).toBe(false);
  });

  it("the board's channel drives the audit's sales (S1)", async () => {
    renderWithRouter(<MetricasML />);
    await screen.findByText(PRODUCTO);
    const canal = await screen.findByRole('group', { name: 'Canal' });
    await userEvent.click(within(canal).getByRole('button', { name: 'Todo' }));
    await waitFor(() => expect(lastAudit().canal).toBe('todo'));
  });

  it('"Ocultar sin stock" is a filter of the Filtros panel, off by default, handed to the audit (S6)', async () => {
    renderWithRouter(<MetricasML />);
    await screen.findByText(PRODUCTO);
    const chip = within(screen.getByRole('region', { name: 'Filtros' })).getByRole('switch', { name: 'Ocultar sin stock' });
    expect(chip).toHaveAttribute('aria-checked', 'false');
    await userEvent.click(chip);
    await waitFor(() => expect(lastAudit().ocultarSinStock).toBe(true));
  });

  it('a link with sin_stock=ocultar opens with it on (the presets keep it as the other filters)', async () => {
    renderWithRouter(<MetricasML />, { initialEntries: ['/metricas-ml?sin_stock=ocultar'] });
    await screen.findByText(PRODUCTO);
    expect(screen.getByRole('switch', { name: 'Ocultar sin stock' })).toHaveAttribute('aria-checked', 'true');
    expect(lastAudit().ocultarSinStock).toBe(true);
  });
});
