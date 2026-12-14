/**
 * Menu search in the sidebar (owner: "hay que hacer un buscador para el menú porque ya está complicado encontrar
 * todo"): it finds only the entries the user can see, the results replace the sections while there is text, and
 * with the sidebar collapsed a button opens the same search as a palette.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Sidebar from './Sidebar';
import { reiniciarMenuPersonal } from '../store/menuPersonalStore';
import { useLocation } from 'react-router-dom';

function Ubicacion() {
  return <p data-testid="ubicacion">{useLocation().pathname}</p>;
}

const mockApi = vi.hoisted(() => ({ get: vi.fn(), guardar: vi.fn(), restablecer: vi.fn() }));
vi.mock('../services/api', () => ({
  marcasPmAPI: { misTitularidades: () => Promise.resolve({ data: { total: 0 } }) },
  menuPersonalAPI: mockApi,
}));

// The user may open Tienda, RMA Seguimiento and Reclamos ML (plus the entries any user sees); nothing else.
const PERMISOS = new Set(['productos.ver_tienda', 'rma.ver']);
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (codigo) => PERMISOS.has(codigo),
    tieneAlgunPermiso: (codigos) => codigos.some((codigo) => PERMISOS.has(codigo)),
  }),
}));

const caja = () => screen.getByRole('combobox', { name: 'Buscar en el menú' });

beforeEach(() => {
  vi.clearAllMocks();
  reiniciarMenuPersonal();
  localStorage.clear();
  mockApi.get.mockResolvedValue({ data: { ocultos: ['/claims'], inicio: null } });
});

describe('Sidebar — menu search', () => {
  it('finds only the entries the user may see, and the results replace the sections', async () => {
    const user = userEvent.setup();
    renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
    await waitFor(() => expect(mockApi.get).toHaveBeenCalled());

    await user.type(caja(), 'r');
    const opciones = screen.getAllByRole('option').map((o) => o.textContent);
    expect(opciones.some((t) => t.startsWith('RMA Seguimiento'))).toBe(true);
    expect(opciones.find((t) => t.startsWith('RMA Seguimiento'))).not.toContain('oculto');
    // No permission (Producción, Traza...): not found.
    expect(opciones.some((t) => /Producción|Traza/.test(t))).toBe(false);
    expect(screen.getByRole('navigation', { hidden: true })).not.toBeVisible();

    await user.clear(caja());
    expect(screen.getByRole('navigation')).toBeVisible();
  });

  it('an entry hidden in the personal menu is still found, tagged "oculto", and Enter opens it', async () => {
    const user = userEvent.setup();
    renderWithRouter(
      <>
        <Sidebar />
        <Ubicacion />
      </>,
      { initialEntries: ['/tienda'] },
    );
    await waitFor(() => expect(mockApi.get).toHaveBeenCalled());
    // Hidden in the sidebar as before.
    expect(screen.queryByRole('link', { name: /Reclamos ML/ })).not.toBeInTheDocument();

    await user.type(caja(), 'reclamos');
    const opcion = screen.getByRole('option', { name: /Reclamos ML/ });
    expect(opcion).toHaveTextContent('oculto');
    await user.keyboard('{Enter}');
    expect(screen.getByTestId('ubicacion')).toHaveTextContent('/claims');
  });

  it('a keyword finds the entry, and Enter opens it', async () => {
    const user = userEvent.setup();
    renderWithRouter(
      <>
        <Sidebar />
        <Ubicacion />
      </>,
      { initialEntries: ['/tienda'] },
    );
    await user.type(caja(), 'garantias{Enter}');
    expect(screen.getByTestId('ubicacion')).toHaveTextContent('/rma');
    expect(caja()).toHaveValue('');
  });

  it('typing, then the sidebar folds and opens again: the menu is back (no stuck search)', async () => {
    localStorage.setItem('sidebarPinned', 'false');
    const user = userEvent.setup();
    renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
    const aside = document.querySelector('aside');
    fireEvent.mouseEnter(aside);
    await user.type(caja(), 'rma');
    fireEvent.mouseLeave(aside);
    fireEvent.mouseEnter(aside);

    expect(caja()).toHaveValue('');
    expect(screen.getByRole('navigation')).toBeVisible();
  });

  it('collapsed, the search button opens a palette; Esc closes it', async () => {
    localStorage.setItem('sidebarPinned', 'false');
    const user = userEvent.setup();
    renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();

    // Hovering the collapsed sidebar already expands it (box on top); the button is for the keyboard and touch.
    screen.getByRole('button', { name: 'Buscar en el menú' }).focus();
    await user.keyboard('{Enter}');
    const paleta = screen.getByRole('dialog', { name: 'Buscar en el menú' });
    const enPaleta = within(paleta).getByRole('combobox', { name: 'Buscar en el menú' });
    expect(enPaleta).toHaveFocus();
    await user.type(enPaleta, 'rma');
    expect(within(paleta).getByRole('option', { name: /RMA Seguimiento/ })).toBeInTheDocument();

    await user.keyboard('{Escape}{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  describe('shortcut "º" (the key left of 1)', () => {
    it('"º" outside a text field goes to the search box, shown in its placeholder', async () => {
      const user = userEvent.setup();
      renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
      expect(caja()).toHaveAttribute('placeholder', 'Buscar en el menú ( º )');
      await user.keyboard('º');
      expect(caja()).toHaveFocus();
      expect(caja()).toHaveValue('');
    });

    it('the same key on another layout (code Backquote) works too', () => {
      renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
      fireEvent.keyDown(document.body, { key: '`', code: 'Backquote' });
      expect(caja()).toHaveFocus();
    });

    it('"/" no longer opens the search', async () => {
      const user = userEvent.setup();
      renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
      await user.keyboard('/');
      expect(caja()).not.toHaveFocus();
    });

    it('"º" typed inside a text field is just typed', async () => {
      const user = userEvent.setup();
      renderWithRouter(
        <>
          <input aria-label="otro campo" />
          <Sidebar />
        </>,
        { initialEntries: ['/tienda'] },
      );
      await user.click(screen.getByRole('textbox', { name: 'otro campo' }));
      await user.keyboard('º');
      expect(screen.getByRole('textbox', { name: 'otro campo' })).toHaveValue('º');
      expect(caja()).not.toHaveFocus();
    });

    it('Ctrl+K is left to the screens (Calcular web masivo)', async () => {
      const user = userEvent.setup();
      renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
      await user.keyboard('{Control>}k{/Control}');
      expect(caja()).not.toHaveFocus();
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    it('on a phone, with the menu closed, "º" opens the palette', async () => {
      const original = window.matchMedia;
      window.matchMedia = (query) => ({ matches: query === '(max-width: 768px)', media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
      try {
        const user = userEvent.setup();
        renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
        await user.keyboard('º');
        expect(screen.getByRole('dialog', { name: 'Buscar en el menú' })).toBeInTheDocument();
      } finally {
        window.matchMedia = original;
      }
    });

    it('while editing the menu "º" does nothing', async () => {
      const user = userEvent.setup();
      renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
      await waitFor(() => expect(screen.getByRole('button', { name: 'Editar menú' })).toBeEnabled());
      await user.click(screen.getByRole('button', { name: 'Editar menú' }));
      await user.keyboard('º');
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    });

    it('with the sidebar collapsed "º" opens the palette', async () => {
      localStorage.setItem('sidebarPinned', 'false');
      const user = userEvent.setup();
      renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
      await user.keyboard('º');
      const paleta = screen.getByRole('dialog', { name: 'Buscar en el menú' });
      expect(within(paleta).getByRole('combobox')).toHaveFocus();
    });
  });
});
