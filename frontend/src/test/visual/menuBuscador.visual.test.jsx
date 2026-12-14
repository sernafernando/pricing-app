/**
 * Menu search in a real browser (owner: "hay que hacer un buscador para el menú porque ya está complicado encontrar
 * todo"): while there is text the results REPLACE the sections. jsdom ignores the CSS, so only a real browser shows
 * whether `.nav`'s own `display` beats `[hidden]`.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api, { marcasPmAPI, menuPersonalAPI } from '../../services/api';
import Sidebar from '../../components/Sidebar';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true, permisos: [], cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

beforeEach(() => {
  localStorage.setItem('sidebarPinned', 'true');
  vi.spyOn(api, 'get').mockResolvedValue({ data: [] });
  vi.spyOn(marcasPmAPI, 'misTitularidades').mockResolvedValue({ data: { total: 0 } });
  vi.spyOn(menuPersonalAPI, 'get').mockResolvedValue({ data: { ocultos: [], inicio: null } });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe.each(['light', 'dark'])('Menu search (%s)', (theme) => {
  it('the results replace the sections while there is text, and the sections come back after Esc', async () => {
    await page.viewport(1440, 900);
    setTheme(theme);
    render(
      <MemoryRouter initialEntries={['/tienda']}>
        <Sidebar />
      </MemoryRouter>,
    );
    const caja = page.getByRole('combobox', { name: 'Buscar en el menú' });
    await expect.element(caja).toBeVisible();
    const nav = caja.element().closest('aside').querySelector('nav');
    expect(getComputedStyle(nav).display).not.toBe('none');

    await userEvent.fill(caja, 'sueldos');
    await expect.element(page.getByRole('option', { name: /Sueldos/ })).toBeVisible();
    expect(getComputedStyle(nav).display).toBe('none');

    await userEvent.keyboard('{Escape}');
    expect(getComputedStyle(nav).display).not.toBe('none');
  });
});
