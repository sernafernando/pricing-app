/**
 * Setup Markups: saving the Sugerido sends the Sugerido and never the Gremio the page shows, which may be an old one
 * (someone else changed it since the page was loaded).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SetupMarkups from './SetupMarkups';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const ASUS = { comp_id: 1, brand_id: 10, brand_desc: 'ASUS', markup_id: 5, markup_porcentaje: 8.25, markup_sugerido: 3, markup_activo: true };
const MOUSE = { id: 9, item_id: 42, codigo: 'M-1', descripcion: 'Mouse', markup_porcentaje: 6, markup_sugerido: 4, activo: true };

describe('Setup Markups: saving the Sugerido', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockImplementation((url) => {
      if (url.startsWith('/markups-tienda/brands')) return Promise.resolve({ data: [ASUS] });
      if (url.startsWith('/markups-tienda/productos')) return Promise.resolve({ data: [MOUSE] });
      if (url.startsWith('/markups-tienda/stats')) return Promise.resolve({ data: {} });
      if (url.startsWith('/markups-tienda/config/')) return Promise.resolve({ data: { valor: 0 } });
      return Promise.resolve({ data: [] });
    });
    api.post.mockResolvedValue({ data: {} });
  });

  async function editar(user, nombre, actual, nuevo) {
    const fila = (await screen.findByText(nombre)).closest('tr');
    await user.click(within(fila).getByText(actual));
    const campo = within(fila).getByDisplayValue(actual);
    await user.clear(campo);
    if (nuevo) await user.type(campo, nuevo);
    await user.keyboard('{Enter}');
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    return api.post.mock.calls[0];
  }

  it('of a brand sends no Gremio', async () => {
    render(<SetupMarkups />);
    expect(await editar(userEvent.setup(), 'ASUS', '3', '7')).toEqual([
      '/markups-tienda/brands/1/10/markup',
      { comp_id: 1, brand_id: 10, brand_desc: 'ASUS', markup_sugerido: 7, activo: true },
    ]);
  });

  it('of a product sends no Gremio, and an empty one is sent as null', async () => {
    render(<SetupMarkups />);
    expect(await editar(userEvent.setup(), 'Mouse', '4', '')).toEqual([
      '/markups-tienda/productos/42/markup',
      { item_id: 42, codigo: 'M-1', descripcion: 'Mouse', markup_sugerido: null, activo: true },
    ]);
  });

  it('shows why a save was refused', async () => {
    api.post.mockRejectedValue({ response: { data: { error: { message: 'Este producto ya no tiene markup propio.' } } } });
    render(<SetupMarkups />);
    await editar(userEvent.setup(), 'Mouse', '4', '7');
    expect(await screen.findByText('Este producto ya no tiene markup propio.')).toBeInTheDocument();
  });
});
