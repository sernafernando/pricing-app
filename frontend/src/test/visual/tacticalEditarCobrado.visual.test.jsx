/**
 * Editar on a collected tactical (owner 18/12: "tiene que traer siempre el desplegable del lateral con todos los
 * campos") in real Chromium: the same full Editar tactical screen as any other tactical, with the notice that its
 * money stays until the collection is undone.
 *
 * Screenshots are written only when `VITE_TACTICAL_SHOTS_DIR` is set (PR evidence).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import TacticalNuevo from '../../pages/TacticalNuevo';
import api, { productosAPI } from '../../services/api';
import { COBRANZA_FONDO, TACTICAL_BPS } from '../../components/tacticals/tacticalsFixtures';

const SHOTS_DIR = import.meta.env.VITE_TACTICAL_SHOTS_DIR;

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn() },
  productosAPI: { marcas: vi.fn(), categorias: vi.fn() },
}));

vi.mock('../../services/sellInAPI', () => ({
  sellInAPI: { operaciones: vi.fn() },
}));

const COBRADO = { ...TACTICAL_BPS, cobranza: COBRANZA_FONDO };

beforeEach(() => {
  productosAPI.marcas.mockResolvedValue({ data: { marcas: ['HP', 'TP-Link'] } });
  productosAPI.categorias.mockResolvedValue({ data: { categorias: ['Monitores', 'Notebooks'] } });
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/tacticals/1' ? COBRADO : {} }));
});

const Shell = ({ children }) => (
  <div style={{ paddingTop: 'var(--cf-topbar-height)', paddingLeft: 'var(--cf-sidebar-width-collapsed)' }}>{children}</div>
);

describe.each([
  { width: 1440, height: 900, theme: 'light' },
  { width: 1440, height: 900, theme: 'dark' },
])('Editar a collected tactical at $width px, $theme', ({ width, height, theme }) => {
  it('opens the full Editar tactical screen with every field and says what can change', async () => {
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <MemoryRouter initialEntries={['/sell-in/tactical/nuevo?tipo=sell_out&editar=1']}>
        <Shell>
          <Routes>
            <Route path="/sell-in/tactical/nuevo" element={<TacticalNuevo />} />
          </Routes>
        </Shell>
      </MemoryRouter>,
    );
    await expect.element(screen.getByRole('heading', { name: 'Editar tactical' })).toBeVisible();
    await expect.element(screen.getByRole('note')).toHaveTextContent('Este tactical está cobrado');
    await expect.element(screen.getByLabelText('Monto de la línea 2')).toBeVisible();
    await expect.element(screen.getByLabelText('Tope de unidades, línea 2')).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/tactical-editar-cobrado-${theme}-${width}.png` });
  });
});
