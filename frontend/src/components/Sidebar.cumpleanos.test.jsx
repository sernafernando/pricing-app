/**
 * The Cumpleaños screen is back (owner, 2026-12-15): Consultas → Cumpleaños, with its own permission (owner 21/12:
 * cumpleanos.ver) and nothing else.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Sidebar from './Sidebar';
import { reiniciarMenuPersonal } from '../store/menuPersonalStore';

const mockApi = vi.hoisted(() => ({ get: vi.fn(), guardar: vi.fn(), restablecer: vi.fn() }));
vi.mock('../services/api', () => ({
  marcasPmAPI: { misTitularidades: () => Promise.resolve({ data: { total: 0 } }) },
  menuPersonalAPI: mockApi,
}));

// A deposit user: only the Cumpleaños module's own permission.
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (c) => c === 'cumpleanos.ver', tieneAlgunPermiso: () => false }),
}));

beforeEach(() => {
  vi.clearAllMocks();
  reiniciarMenuPersonal();
  localStorage.clear();
  mockApi.get.mockResolvedValue({ data: { ocultos: [], inicio: null } });
});

describe('Sidebar — Cumpleaños', () => {
  it('shows Cumpleaños in Consultas to a user with only cumpleanos.ver', async () => {
    const user = userEvent.setup();
    renderWithRouter(<Sidebar />, { initialEntries: ['/'] });
    await waitFor(() => expect(mockApi.get).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: 'Expandir todos' }));

    const consultas = screen.getAllByRole('button', { expanded: true }).find((b) => b.textContent.trim() === 'Consultas');
    expect(consultas).toBeDefined();
    const links = [...consultas.parentElement.querySelectorAll('a')];
    expect(links.map((a) => a.textContent.trim())).toEqual(['Cumpleaños']);
    expect(links[0]).toHaveAttribute('href', '/cumpleanos');
  });
});
