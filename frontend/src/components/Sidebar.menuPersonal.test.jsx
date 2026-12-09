/**
 * Personal sidebar menu (ODD menu-personal S1, S2, S5): each user hides the entries they do not use and picks a
 * home page from an edit mode opened by a button at the bottom of the sidebar. Hiding only shortens the sidebar;
 * the saved menu lives in the backend (`/api/menu-personal`).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Sidebar from './Sidebar';
import { useMenuPersonalStore, reiniciarMenuPersonal } from '../store/menuPersonalStore';

const mockApi = vi.hoisted(() => ({
  get: vi.fn(),
  guardar: vi.fn(),
  restablecer: vi.fn(),
}));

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

function guardado(menu) {
  mockApi.get.mockResolvedValue({ data: menu });
}

async function renderSidebar() {
  const user = userEvent.setup();
  renderWithRouter(<Sidebar />, { initialEntries: ['/tienda'] });
  await waitFor(() => expect(mockApi.get).toHaveBeenCalled());
  // Expand every section so each permitted link is in the document.
  await user.click(screen.getByRole('button', { name: 'Expandir todos' }));
  return user;
}

const link = (name) => screen.queryByRole('link', { name: new RegExp(`^${name}`) });

beforeEach(() => {
  vi.clearAllMocks();
  reiniciarMenuPersonal();
  mockApi.guardar.mockImplementation((menu) => Promise.resolve({ data: menu }));
  mockApi.restablecer.mockResolvedValue({ status: 204 });
});

describe('Sidebar — hidden entries (S1)', () => {
  it('leaves the saved hidden entries out of the sidebar and keeps the others', async () => {
    guardado({ ocultos: ['/claims'], inicio: null });
    await renderSidebar();
    await waitFor(() => expect(link('Reclamos ML')).not.toBeInTheDocument());
    expect(link('RMA Seguimiento')).toHaveAttribute('href', '/rma');
    expect(link('Tienda')).toHaveAttribute('href', '/tienda');
  });

  it('drops a section whose entries are all hidden', async () => {
    guardado({ ocultos: ['/claims', '/rma'], inicio: null });
    await renderSidebar();
    await waitFor(() => expect(screen.queryByRole('button', { name: /Soporte/ })).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: /Productos/ })).toBeInTheDocument();
  });

  it('marks the chosen home page in the sidebar', async () => {
    guardado({ ocultos: [], inicio: '/rma' });
    await renderSidebar();
    await waitFor(() => expect(within(link('RMA Seguimiento')).getByLabelText('Página de inicio')).toBeInTheDocument());
    expect(within(link('Tienda')).queryByLabelText('Página de inicio')).not.toBeInTheDocument();
  });
});

describe('Sidebar — edit mode (S2, S5)', () => {
  it('lists one checkbox per permitted entry, hidden ones unticked, and none for entries the user cannot open', async () => {
    guardado({ ocultos: ['/claims'], inicio: null });
    const user = await renderSidebar();
    await user.click(await screen.findByRole('button', { name: 'Editar menú' }));

    expect(screen.getByRole('checkbox', { name: 'Mostrar Tienda' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Mostrar RMA Seguimiento' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Mostrar Reclamos ML' })).not.toBeChecked();
    expect(screen.queryByRole('checkbox', { name: 'Mostrar Admin' })).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Mostrar Empleados' })).not.toBeInTheDocument();
    // While editing, entries are choices, not links.
    expect(link('Tienda')).not.toBeInTheDocument();
  });

  it('saves the unticked entries and the chosen home, then shows the shorter sidebar', async () => {
    guardado({ ocultos: [], inicio: null });
    const user = await renderSidebar();
    await user.click(await screen.findByRole('button', { name: 'Editar menú' }));

    await user.click(screen.getByRole('checkbox', { name: 'Mostrar Reclamos ML' }));
    const casa = screen.getByRole('button', { name: 'Elegir RMA Seguimiento como página de inicio' });
    await user.click(casa);
    expect(casa).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(mockApi.guardar).toHaveBeenCalledWith({ ocultos: ['/claims'], inicio: '/rma' });
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Guardar' })).not.toBeInTheDocument());
    expect(link('Reclamos ML')).not.toBeInTheDocument();
    expect(within(link('RMA Seguimiento')).getByLabelText('Página de inicio')).toBeInTheDocument();
  });

  it('keeps one home page at a time and pressing it again clears it', async () => {
    guardado({ ocultos: [], inicio: '/tienda' });
    const user = await renderSidebar();
    await user.click(await screen.findByRole('button', { name: 'Editar menú' }));

    const tienda = screen.getByRole('button', { name: 'Elegir Tienda como página de inicio' });
    const rma = screen.getByRole('button', { name: 'Elegir RMA Seguimiento como página de inicio' });
    expect(tienda).toHaveAttribute('aria-pressed', 'true');
    await user.click(rma);
    expect(tienda).toHaveAttribute('aria-pressed', 'false');
    expect(rma).toHaveAttribute('aria-pressed', 'true');
    await user.click(rma);
    expect(rma).toHaveAttribute('aria-pressed', 'false');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));
    expect(mockApi.guardar).toHaveBeenCalledWith({ ocultos: [], inicio: null });
  });

  it('Cancelar discards the changes and saves nothing', async () => {
    guardado({ ocultos: [], inicio: null });
    const user = await renderSidebar();
    await user.click(await screen.findByRole('button', { name: 'Editar menú' }));
    await user.click(screen.getByRole('checkbox', { name: 'Mostrar Reclamos ML' }));
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));

    expect(mockApi.guardar).not.toHaveBeenCalled();
    expect(link('Reclamos ML')).toHaveAttribute('href', '/claims');
  });

  it('Restablecer forgets the saved menu: every permitted entry is back and no home is chosen', async () => {
    guardado({ ocultos: ['/claims'], inicio: '/rma' });
    const user = await renderSidebar();
    await user.click(await screen.findByRole('button', { name: 'Editar menú' }));
    await user.click(screen.getByRole('button', { name: 'Restablecer' }));

    expect(mockApi.restablecer).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(link('Reclamos ML')).toHaveAttribute('href', '/claims'));
    expect(within(link('RMA Seguimiento')).queryByLabelText('Página de inicio')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar' })).not.toBeInTheDocument();
  });

  it('stays in edit mode with an error when saving fails', async () => {
    guardado({ ocultos: [], inicio: null });
    mockApi.guardar.mockRejectedValue(new Error('500'));
    const user = await renderSidebar();
    await user.click(await screen.findByRole('button', { name: 'Editar menú' }));
    await user.click(screen.getByRole('checkbox', { name: 'Mostrar Reclamos ML' }));
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo guardar el menú');
    expect(screen.getByRole('checkbox', { name: 'Mostrar Reclamos ML' })).not.toBeChecked();
  });
});

describe('Sidebar — edit mode needs the saved menu (never overwrite it with the defaults)', () => {
  it('keeps "Editar menú" disabled while the saved menu is loading', async () => {
    mockApi.get.mockReturnValue(new Promise(() => {}));
    await renderSidebar();
    expect(screen.getByRole('button', { name: 'Editar menú' })).toBeDisabled();
  });

  it('keeps "Editar menú" disabled when the saved menu could not be read, so Guardar cannot erase it', async () => {
    mockApi.get.mockRejectedValue(new Error('500'));
    await renderSidebar();
    await waitFor(() => expect(useMenuPersonalStore.getState().cargado).toBe(true));
    expect(screen.getByRole('button', { name: 'Editar menú' })).toBeDisabled();
    expect(mockApi.guardar).not.toHaveBeenCalled();
  });
});
