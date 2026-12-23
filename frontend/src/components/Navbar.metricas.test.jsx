/**
 * ODD vpf-pdf-metricas L26 (A): ML metrics and the ventas por fuera are two views of ONE page, so the navbar has one
 * "Métricas" entry on /metricas-ml (desktop Reportes dropdown and mobile menu), shown with ml_metricas.ver,
 * ventas_ml.ver_dashboard (the old ML dashboard's) OR ventas_fuera.ver_metricas_pdf; the page picks the channel each viewer may use. "Métricas ML" (the old dashboard)
 * and "Ventas por Fuera" are gone; the other Reportes entries stay as they were.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import Navbar from './Navbar';
import api from '../services/api';

const { granted, auth } = vi.hoisted(() => ({ granted: { set: new Set() }, auth: { user: { username: 'u' } } }));

// A logged-in user: the navbar asks for "facturado hoy" only with one.
vi.mock('../store/authStore', () => ({
  useAuthStore: (select) => select({ user: auth.user, logout: () => {} }),
}));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (codigo) => granted.set.has(codigo),
    tieneAlgunPermiso: (codigos) => codigos.some((c) => granted.set.has(c)),
  }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../services/api', () => ({
  default: { get: vi.fn(() => Promise.resolve({ data: { total_ventas_ml: 1234 } })) },
}));

// NotificationBell needs the SSE provider and ThemeToggle the theme one; neither is under test.
vi.mock('./NotificationBell', () => ({ default: () => null }));
vi.mock('./ThemeToggle', () => ({ default: () => null }));

beforeEach(() => {
  vi.clearAllMocks();
});

function renderNavbar(codigos, entry = '/') {
  granted.set = new Set(codigos);
  render(
    <MemoryRouter initialEntries={[entry]}>
      <Navbar />
    </MemoryRouter>,
  );
}

// The dropdown opens on hover (a click right after the hover toggles it closed again).
async function openReportes() {
  await userEvent.setup().hover(screen.getByText('Reportes ▾'));
}

async function openMobile() {
  await userEvent.setup().click(screen.getByRole('button', { name: 'Toggle menu' }));
}

const link = (name) => screen.queryByRole('link', { name });

describe('Navbar — one Métricas entry (desktop Reportes dropdown)', () => {
  it('links "Métricas" to /metricas-ml with ml_metricas.ver alone', async () => {
    renderNavbar(['ml_metricas.ver']);
    await openReportes();
    expect(link('Métricas')).toHaveAttribute('href', '/metricas-ml');
  });

  it('links "Métricas" to /metricas-ml with ventas_fuera.ver_metricas_pdf alone', async () => {
    renderNavbar(['ventas_fuera.ver_metricas_pdf']);
    await openReportes();
    expect(link('Métricas')).toHaveAttribute('href', '/metricas-ml');
  });

  it('lists "Métricas" once and neither "Métricas ML" nor "Ventas por Fuera" with every permission', async () => {
    renderNavbar(['ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf', 'ventas_ml.ver_dashboard']);
    await openReportes();
    expect(screen.getAllByRole('link', { name: 'Métricas' })).toHaveLength(1);
    expect(link('Métricas ML')).not.toBeInTheDocument();
    expect(link('Ventas por Fuera')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /dashboard-metricas-ml/ })).not.toBeInTheDocument();
    for (const anchor of screen.getAllByRole('link')) expect(anchor).not.toHaveAttribute('href', '/dashboard-metricas-ml');
  });

  it('links "Métricas" with the old dashboard permission alone (ventas_ml.ver_dashboard opens canal=ml)', async () => {
    renderNavbar(['ventas_ml.ver_dashboard']);
    await openReportes();
    expect(link('Métricas')).toHaveAttribute('href', '/metricas-ml');
  });

  it('shows no Reportes dropdown without any Métricas or Reportes permission', () => {
    renderNavbar(['ventas_ml.ver_ganancia']);
    expect(screen.queryByText('Reportes ▾')).not.toBeInTheDocument();
  });

  it('keeps Operaciones por Fuera, Ventas por Fuera (anterior) and Tienda Nube as they were', async () => {
    renderNavbar(['ventas_fuera.ver_metricas_pdf', 'ventas_fuera.ver_dashboard', 'ventas_tn.ver_dashboard']);
    await openReportes();
    expect(link('Operaciones por Fuera')).toHaveAttribute('href', '/ventas-fuera-listado');
    expect(link('Ventas por Fuera (anterior)')).toHaveAttribute('href', '/dashboard-ventas-fuera');
    expect(link('Tienda Nube')).toHaveAttribute('href', '/dashboard-tienda-nube');
  });

  it('marks Reportes active on /metricas-ml whatever the channel', () => {
    renderNavbar(['ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf'], '/metricas-ml?canal=todo');
    const activo = screen.getByText('Reportes ▾').className;
    cleanup();
    renderNavbar(['ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf'], '/productos');
    const inactivo = screen.getByText('Reportes ▾').className;
    const tokens = (className) => className.split(/\s+/).filter(Boolean);
    expect(tokens(activo).length).toBeGreaterThan(tokens(inactivo).length);
  });
});

describe('Navbar — one Métricas entry (mobile menu)', () => {
  it('links "Métricas" to /metricas-ml and drops Métricas ML and Ventas por Fuera', async () => {
    renderNavbar(['ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf', 'ventas_ml.ver_dashboard']);
    await openMobile();
    expect(screen.getAllByRole('link', { name: 'Métricas' })).toHaveLength(1);
    expect(link('Métricas')).toHaveAttribute('href', '/metricas-ml');
    expect(link('Métricas ML')).not.toBeInTheDocument();
    expect(link('Ventas por Fuera')).not.toBeInTheDocument();
    expect(link('Operaciones por Fuera')).toHaveAttribute('href', '/ventas-fuera-listado');
  });

  it('shows "Métricas" to a PDF-only viewer', async () => {
    renderNavbar(['ventas_fuera.ver_metricas_pdf']);
    await openMobile();
    expect(link('Métricas')).toHaveAttribute('href', '/metricas-ml');
  });
});

describe('Navbar — the "Hoy ML" amount', () => {
  it('opens the board on its ML view, not the old dashboard', async () => {
    renderNavbar(['ml_metricas.ver']);
    const hoy = await screen.findByTitle(/Facturado ML hoy/);
    expect(within(hoy).getByText('Hoy ML:')).toBeInTheDocument();
    expect(hoy).toHaveAttribute('href', '/metricas-ml?canal=ml');
  });
});

// metricas-vendedor-scope (09/12): /dashboard-ml/metricas-generales now answers 403 to whoever cannot open Métricas
// ML, so the navbar asks for "facturado hoy" only for them.
describe('Navbar — "facturado hoy" only for who opens Métricas ML', () => {
  const pidioFacturado = () =>
    api.get.mock.calls.some(([url]) => String(url).startsWith('/dashboard-ml/metricas-generales'));

  it.each([['ml_metricas.ver'], ['ventas_ml.ver_dashboard']])('asks for it with %s', (codigo) => {
    renderNavbar([codigo]);
    expect(pidioFacturado()).toBe(true);
  });

  it('does not ask for it without a Métricas ML permission (only por fuera)', () => {
    renderNavbar(['ventas_fuera.ver_metricas_pdf']);
    expect(pidioFacturado()).toBe(false);
  });
});
