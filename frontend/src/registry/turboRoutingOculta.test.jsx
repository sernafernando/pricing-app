/**
 * Turbo Routing is hidden by one switch (registry/turboRoutingSwitch.js) and comes back whole with it. The user here
 * has every permission, Turbo's included: what hides the page is the switch.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';

const mockApi = vi.hoisted(() => ({ get: vi.fn(), guardar: vi.fn(), restablecer: vi.fn() }));
vi.mock('../services/api', () => ({
  default: { get: vi.fn(() => Promise.resolve({ data: {} })) },
  marcasPmAPI: { misTitularidades: () => Promise.resolve({ data: { total: 0 } }) },
  menuPersonalAPI: mockApi,
}));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: () => true,
    tieneAlgunPermiso: () => true,
    tieneTodosPermisos: () => true,
    loading: false,
    initialized: true,
  }),
  PermisosProvider: ({ children }) => children,
}));
const sesion = vi.hoisted(() => ({
  user: { id: 1, username: 'u' }, token: 'test-token', isAuthenticated: true, logout: () => {}, checkAuth: () => {},
}));
vi.mock('../store/authStore', () => ({
  useAuthStore: Object.assign((selector) => (selector ? selector(sesion) : sesion), { subscribe: () => () => {} }),
}));
// The frame of the app and the landing page, not what is tested.
vi.mock('../components/AppLayout', async () => ({ default: (await import('react-router-dom')).Outlet }));
vi.mock('../components/PwaUpdatePrompt', () => ({ default: () => null }));
vi.mock('../components/PwaApp', () => ({ default: () => null }));
vi.mock('../components/ModalCalculadora', () => ({ default: () => null }));
vi.mock('../components/NotificationBell', () => ({ default: () => null }));
vi.mock('../components/ThemeToggle', () => ({ default: () => null }));
vi.mock('../pages/TurboRouting', () => ({ default: () => <h1>TURBO PAGE</h1> }));
vi.mock('../pages/Inicio', () => ({ default: () => <h1>INICIO</h1> }));
vi.mock('../pages/PublicacionesML', () => ({ default: () => <h1>PUBLICACIONES</h1> }));

const TURBO = '/turbo-routing';

/** Everything read again with the switch in that position (the real one when `visible` is undefined). */
async function conSwitch(visible, cargar) {
  vi.resetModules();
  if (visible === undefined) vi.doUnmock('./turboRoutingSwitch');
  else vi.doMock('./turboRoutingSwitch', () => ({ TURBO_ROUTING_VISIBLE: visible }));
  return (await cargar()).default;
}

async function abrirApp(visible, direccion) {
  window.history.replaceState({}, '', direccion);
  const App = await conSwitch(visible, () => import('../App'));
  render(<App />);
}

async function abrirEnRouter(visible, cargar) {
  const Componente = await conSwitch(visible, cargar);
  const { container } = render(<MemoryRouter><Componente /></MemoryRouter>);
  return container;
}

beforeEach(() => {
  cleanup();
  localStorage.clear();
  localStorage.setItem('token', 'test-token');
  mockApi.get.mockResolvedValue({ data: { ocultos: [], inicio: null } });
});

describe.each([
  ['as shipped', undefined, false],
  ['off', false, false],
  ['on', true, true],
])('Turbo Routing with the switch %s', (_nombre, visible, seVe) => {
  it(`is ${seVe ? '' : 'not '}in the sidebar nor in its edit mode`, async () => {
    const user = userEvent.setup();
    const container = await abrirEnRouter(visible, () => import('../components/Sidebar'));
    await user.click(screen.getByRole('button', { name: 'Expandir todos' }));
    expect(container.querySelector('a[href="/pedidos-preparacion"]')).not.toBeNull();
    expect(container.querySelector(`a[href="${TURBO}"]`) !== null).toBe(seVe);

    await user.click(await screen.findByRole('button', { name: /editar/i }));
    expect(screen.queryAllByText('Preparación')).not.toHaveLength(0);
    expect(screen.queryAllByText('Turbo').length > 0).toBe(seVe);
  });

  it(`is ${seVe ? '' : 'not '}found by the menu search, by name or by keyword`, async () => {
    const user = userEvent.setup();
    await abrirEnRouter(visible, () => import('../components/Sidebar'));
    const caja = screen.getByRole('combobox');
    for (const texto of ['turbo', 'ruteo']) {
      await user.clear(caja);
      await user.type(caja, texto);
      expect(screen.queryAllByRole('option', { name: /Turbo/ }).length > 0, texto).toBe(seVe);
    }
  });

  it(`is ${seVe ? '' : 'not '}a link of the navbar`, async () => {
    const container = await abrirEnRouter(visible, () => import('../components/Navbar'));
    expect(container.querySelector(`a[href="${TURBO}"]`) !== null).toBe(seVe);
  });

  it(`typed by hand ${seVe ? 'opens the page' : 'goes to the landing, as a page without permission'}`, async () => {
    await abrirApp(visible, TURBO);
    expect(await screen.findByRole('heading', { name: seVe ? 'TURBO PAGE' : 'PUBLICACIONES' })).toBeInTheDocument();
    expect(window.location.pathname).toBe(seVe ? TURBO : '/ml-publicaciones');
  });

  it(`chosen as home page ${seVe ? 'opens it' : 'lands on the first page of the menu, without a loop'}`, async () => {
    mockApi.get.mockResolvedValue({ data: { ocultos: [], inicio: TURBO } });
    await abrirApp(visible, '/');
    await waitFor(() => expect(window.location.pathname).toBe(seVe ? TURBO : '/ml-publicaciones'));
  });

  it(`is ${seVe ? '' : 'not '}in the screen catalog and the help manual`, async () => {
    const SCREENS = await conSwitch(visible, async () => ({ default: (await import('./screenCatalog')).SCREENS }));
    expect(SCREENS.some((s) => s.path === TURBO)).toBe(seVe);

    const { loadAyuda } = await import('../ayuda/loadAyuda');
    const slugs = loadAyuda().flatMap((grupo) => grupo.secciones.map((s) => s.slug));
    expect(slugs).toContain('preparacion');
    expect(slugs.includes('turbo')).toBe(seVe);
  });
});
