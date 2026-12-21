/**
 * ODD vpf-pdf-metricas L26 (A): ML metrics and the ventas por fuera are two views of ONE page, so Reportes has one
 * "Métricas" entry on /metricas-ml, shown with ml_metricas.ver, ventas_ml.ver_dashboard (the old ML dashboard's, now
 * redirected to canal=ml) OR ventas_fuera.ver_metricas_pdf (the page picks the channel each viewer may use). "Métricas ML", "Métricas ML (anterior)" (its route now redirects to the board) and
 * "Ventas por Fuera" are gone.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { cleanup, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Sidebar from './Sidebar';

const { granted } = vi.hoisted(() => ({ granted: { set: new Set() } }));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (codigo) => granted.set.has(codigo),
    tieneAlgunPermiso: (codigos) => codigos.some((c) => granted.set.has(c)),
  }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../services/api', () => ({
  marcasPmAPI: { misTitularidades: vi.fn(() => Promise.resolve({ data: { total: 0 } })) },
  menuPersonalAPI: { get: vi.fn(() => Promise.resolve({ data: { ocultos: [], inicio: null } })) },
}));

beforeEach(() => {
  vi.clearAllMocks();
});

async function openReportes(codigos, entry = '/') {
  granted.set = new Set(codigos);
  renderWithRouter(<Sidebar />, { initialEntries: [entry] });
  // The section opens by itself when one of its items is active.
  if (!screen.queryByRole('link', { name: 'Métricas' })) await userEvent.setup().click(screen.getByText('Reportes'));
}

const tokens = (link) => new Set(link.className.split(/\s+/).filter(Boolean));

describe('Sidebar — a TP-only user with ml_metricas.ver alone', () => {
  // Owner 21/12: "pero dashboard ml le muestra una ventana vieja": the TP-Link role opens Métricas with its own
  // ml_metricas.ver and never gets the old Dashboard ML (ventas_ml.ver_dashboard).
  it('gets "Métricas" and no link to the old Dashboard ML', async () => {
    await openReportes(['ml_metricas.ver', 'tplink.solo']);
    expect(screen.getByRole('link', { name: 'Métricas' })).toHaveAttribute('href', '/metricas-ml');
    const hrefs = screen.getAllByRole('link').map((link) => link.getAttribute('href'));
    expect(hrefs.filter((href) => href?.startsWith('/dashboard-metricas-ml') || href === '/dashboard-tplink')).toEqual([]);
  });
});

describe('Sidebar — one Métricas entry', () => {
  it('the stock audit permission alone: its own "Auditoría de stock" entry and no "Métricas" (owner 16/12)', async () => {
    await openReportes(['ml_publicaciones.ver_auditoria_stock']);
    expect(screen.getByRole('link', { name: 'Auditoría de stock' })).toHaveAttribute('href', '/auditoria-stock');
    expect(screen.queryByRole('link', { name: 'Métricas' })).toBeNull();
  });

  it('Métricas and the stock audit: two entries', async () => {
    await openReportes(['ml_metricas.ver', 'ml_publicaciones.ver_auditoria_stock']);
    expect(screen.getByRole('link', { name: 'Métricas' })).toHaveAttribute('href', '/metricas-ml');
    expect(screen.getByRole('link', { name: 'Auditoría de stock' })).toHaveAttribute('href', '/auditoria-stock');
  });

  it('links "Métricas" to /metricas-ml with ml_metricas.ver alone', async () => {
    await openReportes(['ml_metricas.ver', 'ventas_tn.ver_dashboard']);
    expect(screen.getByRole('link', { name: 'Métricas' })).toHaveAttribute('href', '/metricas-ml');
  });

  it('links "Métricas" to /metricas-ml with ventas_fuera.ver_metricas_pdf alone', async () => {
    await openReportes(['ventas_fuera.ver_metricas_pdf']);
    expect(screen.getByRole('link', { name: 'Métricas' })).toHaveAttribute('href', '/metricas-ml');
  });

  it('lists it once and drops Métricas ML, Métricas ML (anterior) and Ventas por Fuera', async () => {
    await openReportes(['ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf', 'ventas_ml.ver_dashboard']);
    expect(screen.getAllByRole('link', { name: 'Métricas' })).toHaveLength(1);
    expect(screen.queryByRole('link', { name: /^Métricas ML/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Ventas por Fuera' })).not.toBeInTheDocument();
    for (const link of screen.getAllByRole('link')) {
      expect(link).not.toHaveAttribute('href', '/dashboard-metricas-ml');
      expect(link).not.toHaveAttribute('href', '/metricas-ml?canal=fuera');
    }
  });

  it('links "Métricas" with the old dashboard permission alone (ventas_ml.ver_dashboard opens canal=ml)', async () => {
    await openReportes(['ventas_ml.ver_dashboard']);
    expect(screen.getByRole('link', { name: 'Métricas' })).toHaveAttribute('href', '/metricas-ml');
  });

  it('hides it without ml_metricas.ver, ventas_ml.ver_dashboard or ventas_fuera.ver_metricas_pdf', async () => {
    await openReportes(['ventas_tn.ver_dashboard', 'ventas_ml.ver_ganancia']);
    expect(screen.queryByRole('link', { name: 'Métricas' })).not.toBeInTheDocument();
  });

  it('marks it active on /metricas-ml whatever the channel', async () => {
    const ALL = ['ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf', 'ventas_tn.ver_dashboard'];
    for (const entry of ['/metricas-ml', '/metricas-ml?canal=fuera&vendedores=Ana', '/metricas-ml?canal=todo&periodo=7d']) {
      await openReportes(ALL, entry);
      const metricas = tokens(screen.getByRole('link', { name: 'Métricas' }));
      const tn = tokens(screen.getByRole('link', { name: 'Tienda Nube' }));
      expect(metricas.size, entry).toBeGreaterThan(tn.size);
      cleanup();
    }
  });
});
