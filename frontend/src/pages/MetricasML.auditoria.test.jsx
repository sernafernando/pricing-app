/**
 * The stock audit left Métricas ML for its own screen (owner 16/12: "Ítem propio en el menú lateral"): the board has
 * no audit panel nor "Ocultar sin stock", and an old link to the audit here (its permission alone, any
 * sin_stock or an audit tab) lands on /auditoria-stock. The screen itself is AuditoriaStock.test.jsx.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import MetricasML from './MetricasML';
import api from '../services/api';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';

const perms = vi.hoisted(() => ({ audit: true, metricas: true }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso: (code) => (code === 'ml_publicaciones.ver_auditoria_stock' ? perms.audit : perms.metricas),
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

function Donde() {
  const { pathname, search } = useLocation();
  return <p>en {pathname + search}</p>;
}

const renderAt = (entry) =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/metricas-ml" element={<MetricasML />} />
        <Route path="/auditoria-stock" element={<Donde />} />
      </Routes>
    </MemoryRouter>,
  );

const PRODUCTO = 'Impresora Multifunción Epson EcoTank L3250 Color Negro';
const panels = () => [...document.querySelectorAll('[data-panel]')].map((el) => el.dataset.panel);

beforeEach(() => {
  perms.audit = true;
  perms.metricas = true;
  api.get.mockReset();
  api.put.mockReset();
  api.put.mockResolvedValue({ data: {} });
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-metricas/board' ? BOARD_RESPONSE : {} }));
});

describe('the stock audit is no longer part of Métricas ML', () => {
  it('with the audit permission too: the board has no audit panel, no "Ocultar sin stock" and asks no audit', async () => {
    renderAt('/metricas-ml');
    await screen.findByText(PRODUCTO);
    expect(panels()).not.toContain('auditoria');
    expect(panels()).not.toContain('auditoria_valor');
    expect(screen.queryByRole('switch', { name: 'Ocultar sin stock' })).toBeNull();
    expect(api.get.mock.calls.some(([url]) => String(url).includes('stock-audit'))).toBe(false);
  });

  it('with only the audit permission: /metricas-ml goes to /auditoria-stock, without asking the board', async () => {
    perms.metricas = false;
    renderAt('/metricas-ml');
    expect(await screen.findByText('en /auditoria-stock')).toBeInTheDocument();
    expect(api.get.mock.calls.some(([url]) => url === '/ml-metricas/board')).toBe(false);
  });

  it('an old link with sin_stock=ocultar goes to the audit with it on', async () => {
    renderAt('/metricas-ml?sin_stock=ocultar');
    expect(await screen.findByText('en /auditoria-stock?sin_stock=ocultar')).toBeInTheDocument();
  });

  it('an old audit link keeps its search and channel, and the board is not asked', async () => {
    renderAt('/metricas-ml?q=epson&canal=todo&sin_stock=ocultar');
    expect(await screen.findByText('en /auditoria-stock?q=epson&canal=todo&sin_stock=ocultar')).toBeInTheDocument();
    expect(api.get.mock.calls.some(([url]) => url === '/ml-metricas/board')).toBe(false);
  });

  it('an old audit link carries its Marca / Categoría / Subcategoría / PM filters', async () => {
    renderAt('/metricas-ml?marcas=EPSON&categorias=Impresoras&subcategorias=12&pms=7&sin_stock=ocultar');
    expect(
      await screen.findByText('en /auditoria-stock?marcas=EPSON&categorias=Impresoras&subcategorias=12&pms=7&sin_stock=ocultar'),
    ).toBeInTheDocument();
  });

  it('with BOTH permissions, any old sin_stock link goes to the audit with its filters, and the board is not asked', async () => {
    renderAt('/metricas-ml?q=epson&marcas=EPSON&categorias=Impresoras&subcategorias=12&pms=7&sin_stock=mostrar');
    expect(
      await screen.findByText('en /auditoria-stock?q=epson&marcas=EPSON&categorias=Impresoras&subcategorias=12&pms=7&sin_stock=mostrar'),
    ).toBeInTheDocument();
    expect(api.get.mock.calls.some(([url]) => url === '/ml-metricas/board')).toBe(false);
  });

  it.each(['auditoria', 'auditoria_valor'])('with BOTH permissions, an old tab=%s link goes to the audit', async (tab) => {
    renderAt(`/metricas-ml?tab=${tab}&marcas=EPSON&pms=7`);
    expect(await screen.findByText('en /auditoria-stock?marcas=EPSON&pms=7')).toBeInTheDocument();
  });

  it.each(['sin_stock=ocultar', 'tab=auditoria', 'tab=auditoria_valor'])(
    'without the audit permission an old %s link stays on the board, which asks for its rows',
    async (param) => {
      perms.audit = false;
      renderAt(`/metricas-ml?${param}`);
      expect(await screen.findByText(PRODUCTO)).toBeInTheDocument();
      expect(screen.queryByText(/^en \/auditoria-stock/)).toBeNull();
      expect(api.get.mock.calls.some(([url]) => url === '/ml-metricas/board')).toBe(true);
    },
  );

  it('with BOTH permissions, a plain Métricas link stays on the board', async () => {
    renderAt('/metricas-ml?marcas=EPSON');
    expect(await screen.findByText(PRODUCTO)).toBeInTheDocument();
  });

  it('without any permission: the no-permission notice, no redirect', async () => {
    perms.audit = false;
    perms.metricas = false;
    renderAt('/metricas-ml');
    expect(await screen.findByText('No tenés permiso para ver Métricas.')).toBeInTheDocument();
  });
});
