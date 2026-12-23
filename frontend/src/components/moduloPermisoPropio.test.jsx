/**
 * Each module the owner wants to hide from the TP-Link role has its own permission (owner 21/12: "Cumpleaños no
 * debería verlo. Calendario no debería verlo. Mis pendientes no debería verlo. ml Ads no debería verlo ... novedades no
 * deberían verlo. ayuda no deberían verlo." + "las notificaciones no deberían verlas"). Without it the menu entry, the
 * route and the top-bar badge are gone; with it they are as before.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Sidebar from './Sidebar';
import BirthdayBadge from './BirthdayBadge';
import NotificationBell from './NotificationBell';
import { reiniciarMenuPersonal } from '../store/menuPersonalStore';
import { SCREENS } from '../registry/screenCatalog';
import appSource from '../App.jsx?raw';

const permisos = vi.hoisted(() => ({ actuales: new Set() }));
const mockApi = vi.hoisted(() => ({ get: vi.fn(), guardar: vi.fn(), restablecer: vi.fn() }));
const mockRrhh = vi.hoisted(() => ({ cumpleanosHoy: vi.fn() }));
const mockHttp = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));

vi.mock('../services/api', () => ({
  default: mockHttp,
  marcasPmAPI: { misTitularidades: () => Promise.resolve({ data: { total: 0 } }) },
  menuPersonalAPI: mockApi,
  rrhhAPI: mockRrhh,
}));
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../contexts/SSEContext', () => ({ useSSE: () => ({ connected: false, isDegraded: () => false }) }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (codigo) => permisos.actuales.has(codigo),
    tieneAlgunPermiso: (codigos) => codigos.some((c) => permisos.actuales.has(c)),
  }),
}));

const PROPIOS = ['pendientes.ver', 'calendario.ver', 'cumpleanos.ver', 'ml_ads.ver', 'novedades.ver', 'ayuda.ver'];
const ENTRADAS = ['Mis pendientes', 'Calendario', 'Cumpleaños', 'ML Ads', 'Novedades', 'Ayuda'];

beforeEach(() => {
  vi.clearAllMocks();
  reiniciarMenuPersonal();
  localStorage.clear();
  mockApi.get.mockResolvedValue({ data: { ocultos: [], inicio: null } });
  mockRrhh.cumpleanosHoy.mockResolvedValue({ data: { empleados: [{ id: 1, nombre: 'Ana', apellido: 'Demo' }] } });
  mockHttp.get.mockResolvedValue({ data: [] });
});

async function sidebarLinks() {
  const user = userEvent.setup();
  renderWithRouter(<Sidebar />, { initialEntries: ['/'] });
  await waitFor(() => expect(mockApi.get).toHaveBeenCalled());
  await user.click(screen.getByRole('button', { name: 'Expandir todos' }));
  // An entry may carry a "Nuevo" badge inside its link: compare the label only.
  return screen.queryAllByRole('link').map((a) => a.textContent.replace(/Nuevo$/, '').trim());
}

describe('modules with their own permission', () => {
  it('leaves the six entries out of the sidebar for a user without their permissions (the TP-Link role)', async () => {
    // What a TP-Link user keeps: the ML profit view, so ML Ads would show if it still rode on it.
    permisos.actuales = new Set(['ml_metricas.ver', 'ml_metricas.ver_ganancia']);

    const links = await sidebarLinks();

    for (const entrada of ENTRADAS) expect(links, entrada).not.toContain(entrada);
  });

  it('shows the six entries to a user who has their permissions', async () => {
    permisos.actuales = new Set([...PROPIOS, 'ml_metricas.ver_ganancia']);

    const links = await sidebarLinks();

    for (const entrada of ENTRADAS) expect(links, entrada).toContain(entrada);
  });

  it('keeps ML Ads out of the sidebar without ver_ganancia, whose figures it shows', async () => {
    permisos.actuales = new Set(['ml_ads.ver']);

    expect(await sidebarLinks()).not.toContain('ML Ads');
  });

  it('shows ML Ads to a TP-Link user with only the coupons permission (owner 21/12: "tp-link no carga nada")', async () => {
    permisos.actuales = new Set(['ml_metricas.ver', 'ml_ads.ver_cupones', 'tplink.solo']);

    expect(await sidebarLinks()).toContain('ML Ads');
  });

  it('guards each route with its own permission (App.jsx routes mirror the catalog)', () => {
    const porRuta = Object.fromEntries(SCREENS.map((s) => [s.path, s.permisos]));

    expect(porRuta['/inicio']).toEqual(['pendientes.ver']);
    expect(porRuta['/calendario']).toEqual(['calendario.ver']);
    expect(porRuta['/cumpleanos']).toEqual(['cumpleanos.ver']);
    // ML Ads > Cupones has its own permission too (owner 21/12: "tp-link no carga nada"): either opens the page.
    expect(porRuta['/ml-ads-aportes']).toEqual(['ml_ads.ver', 'ml_ads.ver_cupones']);
    expect(porRuta['/novedades']).toEqual(['novedades.ver']);
    expect(porRuta['/ayuda']).toEqual(['ayuda.ver']);
  });

  it('opens the Notificaciones page only with notificaciones.ver too, which every call it makes asks', () => {
    expect(appSource).toMatch(
      /\{ path: '\/notificaciones', component: Notificaciones, permiso: 'reportes\.ver_notificaciones', ademas: \['notificaciones\.ver'\] \}/,
    );
    expect(appSource).toMatch(/permisos=\{ademas \?\? permisos\} requireAll=\{Boolean\(ademas\)\}/);
  });

  it('hides the birthday badge and asks nothing without cumpleanos.ver', () => {
    permisos.actuales = new Set();

    const { container } = render(<BirthdayBadge />);

    expect(container).toBeEmptyDOMElement();
    expect(mockRrhh.cumpleanosHoy).not.toHaveBeenCalled();
  });

  it('keeps the birthday badge with cumpleanos.ver', async () => {
    permisos.actuales = new Set(['cumpleanos.ver']);

    render(<BirthdayBadge />);

    await waitFor(() => expect(mockRrhh.cumpleanosHoy).toHaveBeenCalled());
  });

  it('hides the bell and asks nothing without notificaciones.ver', () => {
    permisos.actuales = new Set(['reportes.ver_notificaciones']);

    const { container } = renderWithRouter(<NotificationBell />);

    expect(container).toBeEmptyDOMElement();
    expect(mockHttp.get).not.toHaveBeenCalled();
  });

  it('keeps the bell with notificaciones.ver', async () => {
    permisos.actuales = new Set(['notificaciones.ver']);

    renderWithRouter(<NotificationBell />);

    await waitFor(() => expect(mockHttp.get).toHaveBeenCalledWith('/notificaciones/stats'));
  });
});
