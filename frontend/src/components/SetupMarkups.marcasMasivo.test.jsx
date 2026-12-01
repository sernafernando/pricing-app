/**
 * Setup Markups > Markups por marca, multiple selection (odd/tasks/markups-marca-multiple.md). Owner: "que a
 * \"markups por marca\" le haga selección multiple para poner varios % juntos, porque es un pijazo uno por uno".
 * Checkboxes per brand, select the filtered ones or all, one % for all of them in one save after an in-app confirm
 * with the count.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SetupMarkups from './SetupMarkups';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const ASUS = { comp_id: 1, brand_id: 10, brand_desc: 'ASUS', markup_id: 5, markup_porcentaje: 8.25, markup_activo: true };
const LOGI = { comp_id: 1, brand_id: 20, brand_desc: 'LOGITECH', markup_id: null, markup_porcentaje: null };
const KING = { comp_id: 1, brand_id: 30, brand_desc: 'KINGSTON', markup_id: null, markup_porcentaje: null };

function apiConMarcas() {
  api.get.mockImplementation((url) => {
    if (url.startsWith('/markups-tienda/brands')) {
      const busqueda = new URLSearchParams(url.split('?')[1] || '').get('busqueda');
      const todas = [ASUS, LOGI, KING];
      return Promise.resolve({
        data: busqueda ? todas.filter((b) => b.brand_desc.includes(busqueda.toUpperCase())) : todas,
      });
    }
    if (url.startsWith('/markups-tienda/stats')) {
      return Promise.resolve({ data: { total_marcas: 3, marcas_con_markup: 1, total_productos: 0, productos_con_markup: 0 } });
    }
    if (url.startsWith('/markups-tienda/config/')) return Promise.resolve({ data: { valor: 0 } });
    return Promise.resolve({ data: [] });
  });
}

async function renderSetup() {
  render(<SetupMarkups />);
  await screen.findByText('LOGITECH');
}

describe('Markups por marca: multiple selection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiConMarcas();
    api.post.mockResolvedValue({ data: { actualizadas: 1, creadas: 1, markup_porcentaje: 12.5 } });
  });

  it('applies one % to the checked brands after a confirm that says how many', async () => {
    const user = userEvent.setup();
    await renderSetup();
    const barra = screen.getByRole('group', { name: 'Selección múltiple de marcas' });
    expect(within(barra).getByText('Ninguna marca seleccionada')).toBeInTheDocument();

    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar ASUS' }));
    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar LOGITECH' }));
    expect(within(barra).getByText('2 marcas seleccionadas')).toBeInTheDocument();

    await user.type(within(barra).getByRole('textbox', { name: 'Markup Gremio % para las marcas seleccionadas' }), '12,5');
    await user.click(within(barra).getByRole('button', { name: 'Aplicar a 2 marcas' }));

    expect(await screen.findByText('¿Poner Markup Gremio 12,5 % a 2 marcas?')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Confirmar' }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/markups-tienda/brands/markup-masivo', {
        marcas: [
          { comp_id: 1, brand_id: 10, brand_desc: 'ASUS' },
          { comp_id: 1, brand_id: 20, brand_desc: 'LOGITECH' },
        ],
        markup_porcentaje: 12.5,
      }),
    );
    await waitFor(() => expect(within(barra).getByText('Ninguna marca seleccionada')).toBeInTheDocument());
    expect(await screen.findByText('Markup 12,5 % guardado en 2 marcas')).toBeInTheDocument();
  });

  it('prints the brand markups in es-AR format', async () => {
    await renderSetup();
    const fila = screen.getByText('ASUS').closest('tr');
    expect(within(fila).getByText('8,25')).toBeInTheDocument();
  });

  it('cancelling the confirm saves nothing and keeps the selection', async () => {
    const user = userEvent.setup();
    await renderSetup();
    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar KINGSTON' }));
    const barra = screen.getByRole('group', { name: 'Selección múltiple de marcas' });
    await user.type(within(barra).getByRole('textbox', { name: 'Markup Gremio % para las marcas seleccionadas' }), '9');
    await user.click(within(barra).getByRole('button', { name: 'Aplicar a 1 marca' }));
    await user.click(await screen.findByRole('button', { name: 'Cancelar' }));

    expect(api.post).not.toHaveBeenCalled();
    expect(within(barra).getByText('1 marca seleccionada')).toBeInTheDocument();
  });

  it('"Seleccionar filtradas" takes the brands of the current search and keeps the earlier ones', async () => {
    const user = userEvent.setup();
    await renderSetup();
    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar ASUS' }));
    await user.type(screen.getByPlaceholderText('Buscar marca...'), 'king');
    await waitFor(() => expect(screen.queryByText('LOGITECH')).not.toBeInTheDocument());

    const barra = screen.getByRole('group', { name: 'Selección múltiple de marcas' });
    await user.click(within(barra).getByRole('button', { name: 'Seleccionar filtradas (1)' }));

    expect(within(barra).getByText('2 marcas seleccionadas')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Seleccionar las marcas filtradas' })).toBeChecked();
  });

  it('"Seleccionar todas" takes every brand, not only the filtered ones', async () => {
    const user = userEvent.setup();
    await renderSetup();
    await user.type(screen.getByPlaceholderText('Buscar marca...'), 'asus');
    await waitFor(() => expect(screen.queryByText('LOGITECH')).not.toBeInTheDocument());

    const barra = screen.getByRole('group', { name: 'Selección múltiple de marcas' });
    await user.click(within(barra).getByRole('button', { name: 'Seleccionar todas' }));

    await waitFor(() => expect(within(barra).getByText('3 marcas seleccionadas')).toBeInTheDocument());
    await user.click(within(barra).getByRole('button', { name: 'Limpiar selección' }));
    expect(within(barra).getByText('Ninguna marca seleccionada')).toBeInTheDocument();
  });

  it('a rejected save shows the reason and keeps the selection', async () => {
    api.post.mockRejectedValue({ response: { data: { detail: 'No tienes permiso para gestionar markups de tienda' } } });
    const user = userEvent.setup();
    await renderSetup();
    await user.click(screen.getByRole('checkbox', { name: 'Seleccionar LOGITECH' }));
    const barra = screen.getByRole('group', { name: 'Selección múltiple de marcas' });
    await user.type(within(barra).getByRole('textbox', { name: 'Markup Gremio % para las marcas seleccionadas' }), '7');
    await user.click(within(barra).getByRole('button', { name: 'Aplicar a 1 marca' }));
    await user.click(await screen.findByRole('button', { name: 'Confirmar' }));

    expect(await screen.findByText('No tienes permiso para gestionar markups de tienda')).toBeInTheDocument();
    expect(within(barra).getByText('1 marca seleccionada')).toBeInTheDocument();
  });

  it('the single brand edit is unchanged', async () => {
    const user = userEvent.setup();
    await renderSetup();
    const fila = screen.getByText('LOGITECH').closest('tr');
    await user.click(within(fila).getByTitle('Editar markup'));
    const input = within(fila).getByPlaceholderText('0.0');
    await user.type(input, '6{Enter}');

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/markups-tienda/brands/1/20/markup', {
        comp_id: 1,
        brand_id: 20,
        brand_desc: 'LOGITECH',
        markup_porcentaje: 6,
        activo: true,
      }),
    );
  });
});
