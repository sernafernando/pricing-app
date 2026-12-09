/**
 * Productos "Filtros Avanzados" panel follows the theme: in the light theme it used to paint a hard-coded near-black
 * background (`rgba(10, 10, 10, 0.95)`) under a `--text-primary` title, so the title was invisible. The panel must be
 * opaque, light in the light theme with a readable title (WCAG AA), and stay dark in the dark theme.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { MemoryRouter } from 'react-router-dom';
import { contrastRatio, rgba, setTheme } from './visualHelpers';
import api from '../../services/api';
import Productos from '../../pages/Productos';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/productos') return Promise.resolve({ data: { productos: [], total: 0 } });
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms') || url === '/offsets-ganancia' || url.startsWith('/equipos')) {
      return Promise.resolve({ data: [] });
    }
    if (url === '/marcas') return Promise.resolve({ data: { marcas: [] } });
    if (url === '/subcategorias') return Promise.resolve({ data: { categorias: [] } });
    return Promise.resolve({ data: {} });
  });
});

afterAll(() => vi.restoreAllMocks());

// WCAG relative luminance of an opaque colour, read back from its contrast against black: (L + 0.05) / 0.05.
const luminanceOf = (color) => contrastRatio(color, 'rgb(0, 0, 0)') * 0.05 - 0.05;

const openPanel = async (theme) => {
  setTheme(theme);
  const screen = await render(
    <MemoryRouter initialEntries={['/productos']}>
      <Productos />
    </MemoryRouter>,
  );
  await screen.getByRole('button', { name: /^Avanzados/ }).click();
  const title = screen.getByRole('heading', { name: 'Filtros Avanzados' });
  await expect.element(title).toBeInTheDocument();
  const heading = title.element();
  return { screen, heading, panel: heading.closest('.advanced-filters-panel') };
};

describe('Productos advanced filters panel (visual)', () => {
  it('is light with a readable title in the light theme', async () => {
    const { screen, heading, panel } = await openPanel('light');
    try {
      const background = getComputedStyle(panel).backgroundColor;
      expect(rgba(background)[3]).toBe(1);
      expect(luminanceOf(background)).toBeGreaterThan(0.8);
      expect(contrastRatio(getComputedStyle(heading).color, background)).toBeGreaterThanOrEqual(4.5);
    } finally {
      screen.unmount();
    }
  });

  it('stays dark with a readable title in the dark theme', async () => {
    const { screen, heading, panel } = await openPanel('dark');
    try {
      const background = getComputedStyle(panel).backgroundColor;
      expect(rgba(background)[3]).toBe(1);
      expect(luminanceOf(background)).toBeLessThan(0.05);
      expect(contrastRatio(getComputedStyle(heading).color, background)).toBeGreaterThanOrEqual(4.5);
    } finally {
      screen.unmount();
    }
  });
});
