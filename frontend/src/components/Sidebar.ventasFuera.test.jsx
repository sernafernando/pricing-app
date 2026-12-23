/**
 * ODD `vpf-metricas-canal-fe` S4/C4 and vpf-pdf-metricas L26 (A): the ventas por fuera board is the "Métricas" entry
 * (Sidebar.metricasMl.test.jsx); "Operaciones por Fuera", "Ventas por Fuera (anterior)" and "Cargas de PDF" keep their
 * own entries and permissions.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen } from '@testing-library/react';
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
  const user = userEvent.setup();
  renderWithRouter(<Sidebar />, { initialEntries: [entry] });
  // The section opens by itself when one of its items is active.
  if (!screen.queryByRole('link', { name: /^Tienda Nube/ }) && !screen.queryByRole('link', { name: /Métricas|Ventas por Fuera|Cargas de PDF/ })) {
    await user.click(screen.getByText('Reportes'));
  }
}

const tokens = (link) => new Set(link.className.split(/\s+/).filter(Boolean));

describe('Sidebar — the ventas por fuera entries besides Métricas', () => {
  it('lists the restored old dashboard as "Ventas por Fuera (anterior)" for ver_dashboard only (vpf-operaciones S4)', async () => {
    await openReportes(['ventas_fuera.ver_dashboard', 'ventas_tn.ver_dashboard']);
    expect(screen.queryByRole('link', { name: 'Ventas por Fuera' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ventas por Fuera (anterior)' })).toHaveAttribute('href', '/dashboard-ventas-fuera');
  });

  it('hides "Ventas por Fuera (anterior)" without ver_dashboard', async () => {
    await openReportes(['ventas_fuera.ver_metricas_pdf']);
    expect(screen.queryByRole('link', { name: 'Ventas por Fuera (anterior)' })).not.toBeInTheDocument();
  });

  it('lists "Operaciones por Fuera" on /ventas-fuera-listado for ver_metricas_pdf (vpf-operaciones S2)', async () => {
    await openReportes(['ventas_fuera.ver_metricas_pdf']);
    expect(screen.getByRole('link', { name: 'Operaciones por Fuera' })).toHaveAttribute('href', '/ventas-fuera-listado');
    expect(screen.getByRole('link', { name: 'Métricas' })).toHaveAttribute('href', '/metricas-ml');
  });

  it('hides "Operaciones por Fuera" without ver_metricas_pdf', async () => {
    await openReportes(['ventas_fuera.subir_pdf', 'ventas_fuera.ver_dashboard']);
    expect(screen.queryByRole('link', { name: 'Operaciones por Fuera' })).not.toBeInTheDocument();
  });

  it('lists "Cargas de PDF" for subir_pdf or ver_metricas_pdf', async () => {
    await openReportes(['ventas_fuera.subir_pdf']);
    expect(screen.getByRole('link', { name: 'Cargas de PDF' })).toHaveAttribute('href', '/metricas-ml/cargas');
    expect(screen.queryByRole('link', { name: 'Ventas por Fuera' })).not.toBeInTheDocument();
  });
});

describe('Sidebar — active item', () => {
  const ALL = ['ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf', 'ventas_fuera.subir_pdf', 'ventas_tn.ver_dashboard'];

  it('marks Cargas de PDF on its own path', async () => {
    await openReportes(ALL, '/metricas-ml/cargas');
    const cargas = tokens(screen.getByRole('link', { name: 'Cargas de PDF' }));
    const tn = tokens(screen.getByRole('link', { name: 'Tienda Nube' }));
    expect(cargas.size).toBeGreaterThan(tn.size);
  });
});
