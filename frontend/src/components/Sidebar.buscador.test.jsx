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
    // No permission (Producción, Traza...) or hidden in the personal menu (Reclamos ML): not found.
    expect(opciones.some((t) => /Producción|Traza|Reclamos ML/.test(t))).toBe(false);
    expect(screen.getByRole('navigation', { hidden: true })).not.toBeVisible();

    await user.clear(caja());
    expect(screen.getByRole('navigation')).toBeVisible();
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
});
