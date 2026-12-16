/**
 * The Auditoría de stock as its own screen (owner 16/12, out of Métricas ML): the Valor stock card and the audit
 * table, with the search, the channel and "Ocultar sin stock" it had there, kept in the URL; same permission
 * (`ml_publicaciones.ver_auditoria_stock`). What the audit asks the server is useMetricasAuditoria's own tests.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import AuditoriaStock from './AuditoriaStock';
import useMetricasAuditoria from '../components/metricasMl/auditoria/useMetricasAuditoria';
import { stockAuditResponse } from '../test/visual/stockAuditFixtures';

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

const granted = vi.hoisted(() => ({ set: new Set() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (code) => granted.set.has(code), cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const AUDIT = 'ml_publicaciones.ver_auditoria_stock';
const lastAudit = () => useMetricasAuditoria.mock.calls.at(-1)[0];

function Query() {
  return <output aria-label="query">{useLocation().search}</output>;
}

const renderAt = (entry = '/auditoria-stock') =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <AuditoriaStock />
      <Query />
    </MemoryRouter>,
  );

beforeEach(() => {
  granted.set = new Set([AUDIT]);
  useMetricasAuditoria.mockReset();
  useMetricasAuditoria.mockImplementation(fakeAudit);
});

describe('Auditoría de stock, its own screen', () => {
  it(`with ${AUDIT}: the Valor stock card and the audit table, on ML, "Ocultar sin stock" off`, async () => {
    renderAt();
    expect(await screen.findByRole('region', { name: 'Valor stock' })).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Auditoría de stock' })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Ocultar sin stock' })).toHaveAttribute('aria-checked', 'false');
    expect(lastAudit()).toMatchObject({ canal: 'ml', searchQuery: '', ocultarSinStock: false, enabled: true });
  });

  it('without it: a notice, and the audit is not asked', () => {
    granted.set = new Set(['ml_metricas.ver']);
    renderAt();
    expect(screen.getByText('No tenés permiso para ver la auditoría de stock.')).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Auditoría de stock' })).toBeNull();
    expect(lastAudit().enabled).toBe(false);
  });

  it('"Ocultar sin stock" goes to the audit and to the URL, and a link with it opens it on', async () => {
    renderAt();
    await userEvent.click(screen.getByRole('switch', { name: 'Ocultar sin stock' }));
    await waitFor(() => expect(lastAudit().ocultarSinStock).toBe(true));
    expect(screen.getByLabelText('query')).toHaveTextContent('sin_stock=ocultar');
  });

  it('a link with q and sin_stock=ocultar opens with both', () => {
    renderAt('/auditoria-stock?q=epson&sin_stock=ocultar');
    expect(screen.getByRole('switch', { name: 'Ocultar sin stock' })).toHaveAttribute('aria-checked', 'true');
    expect(lastAudit()).toMatchObject({ searchQuery: 'epson', ocultarSinStock: true });
  });

  it('the search goes to the audit', async () => {
    renderAt();
    await userEvent.type(screen.getByPlaceholderText('Buscar título, MLA, SKU/EAN o producto'), 'L3250');
    await waitFor(() => expect(lastAudit().searchQuery).toBe('L3250'));
  });

  it('with ML and Por fuera: the channel picker drives the audit sales', async () => {
    granted.set = new Set([AUDIT, 'ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf']);
    renderAt();
    const canal = screen.getByRole('group', { name: 'Canal' });
    await userEvent.click(within(canal).getByRole('button', { name: 'Todo' }));
    await waitFor(() => expect(lastAudit().canal).toBe('todo'));
    expect(screen.getByLabelText('query')).toHaveTextContent('canal=todo');
  });

  it('with the audit permission alone: no channel picker, ML (as in Métricas before)', () => {
    renderAt('/auditoria-stock?canal=todo');
    expect(screen.queryByRole('group', { name: 'Canal' })).toBeNull();
    expect(lastAudit().canal).toBe('ml');
  });
});
