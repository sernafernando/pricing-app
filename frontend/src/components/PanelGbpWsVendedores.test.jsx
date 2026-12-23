/**
 * Admin → Usuarios GBP (gbp-ws-vendedores S2-S6): the GBP web-service user of each seller. The password is write-only:
 * typed on create, then shown only as "Cargada" until "Cambiar" asks for a new one; it is never displayed. "Probar
 * conexión" is a GBP login with that user. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import PanelGbpWsVendedores from './PanelGbpWsVendedores';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const FILA = {
  id: 3,
  sm_id: 7,
  sm_nombre: 'Vendedora Inventada',
  usuario: 'ws.vendedora',
  activo: true,
  tiene_password: true,
  probado_el: null,
  ultimo_error: null,
};

// Invented passwords, made per run: never a literal in the repository.
const CLAVE = crypto.randomUUID();
const OTRA_CLAVE = crypto.randomUUID();

const VENDEDORES = [
  { sm_id: 7, sm_name: 'Vendedora Inventada' },
  { sm_id: 8, sm_name: 'Vendedor Inventado' },
  { sm_id: 8, sm_name: 'Vendedor Inventado' },
];

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) =>
    Promise.resolve({ data: { '/gbp/ws-vendedores': [FILA], '/clientes/filtros/vendedores': VENDEDORES }[url] }),
  );
});

const filaDe = (nombre) => screen.findByRole('row', { name: new RegExp(nombre) });

describe('PanelGbpWsVendedores', () => {
  it('lists each seller with its GBP user and only whether a password is loaded', async () => {
    render(<PanelGbpWsVendedores />);
    const fila = await filaDe('Vendedora Inventada');
    expect(within(fila).getByText('ws.vendedora')).toBeInTheDocument();
    expect(within(fila).getByText('Contraseña cargada')).toBeInTheDocument();
    expect(within(fila).getByText('Activo')).toBeInTheDocument();
  });

  it('creates one with seller, user and password, offering only sellers not loaded yet', async () => {
    api.post.mockResolvedValue({ data: { ...FILA, id: 4, sm_id: 8, sm_nombre: 'Vendedor Inventado', usuario: 'ws.v8' } });
    render(<PanelGbpWsVendedores />);
    await filaDe('Vendedora Inventada');

    fireEvent.click(screen.getByRole('button', { name: /Nuevo usuario/ }));
    const vendedor = screen.getByLabelText('Vendedor');
    expect(within(vendedor).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Elegí un vendedor',
      'Vendedor Inventado',
    ]);
    fireEvent.change(vendedor, { target: { value: '8' } });
    fireEvent.change(screen.getByLabelText('Usuario de GBP'), { target: { value: 'ws.v8' } });
    fireEvent.change(screen.getByLabelText('Contraseña de GBP'), { target: { value: CLAVE } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/gbp/ws-vendedores', {
        sm_id: 8,
        usuario: 'ws.v8',
        password: CLAVE,
      }),
    );
    expect(await filaDe('Vendedor Inventado')).toBeInTheDocument();
  });

  it('editing keeps the stored password until "Cambiar", and never shows it', async () => {
    api.put.mockResolvedValue({ data: { ...FILA, activo: false } });
    render(<PanelGbpWsVendedores />);
    fireEvent.click(within(await filaDe('Vendedora Inventada')).getByRole('button', { name: 'Editar Vendedora Inventada' }));

    expect(screen.getByText('Cargada')).toBeInTheDocument();
    expect(screen.queryByLabelText('Contraseña de GBP')).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/Activo/));
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));

    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/gbp/ws-vendedores/3', { activo: false }));
  });

  it('"Cambiar" sends the new password', async () => {
    api.put.mockResolvedValue({ data: FILA });
    render(<PanelGbpWsVendedores />);
    fireEvent.click(within(await filaDe('Vendedora Inventada')).getByRole('button', { name: 'Editar Vendedora Inventada' }));

    fireEvent.click(screen.getByRole('button', { name: /Cambiar/ }));
    fireEvent.change(screen.getByLabelText('Contraseña de GBP'), { target: { value: OTRA_CLAVE } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));

    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/gbp/ws-vendedores/3', { password: OTRA_CLAVE }));
  });

  it('a new GBP user asks for its password again', async () => {
    render(<PanelGbpWsVendedores />);
    fireEvent.click(within(await filaDe('Vendedora Inventada')).getByRole('button', { name: 'Editar Vendedora Inventada' }));

    fireEvent.change(screen.getByLabelText('Usuario de GBP'), { target: { value: 'ws.nuevo' } });

    expect(screen.getByLabelText('Contraseña de GBP')).toBeRequired();
  });

  it('"Probar conexión" shows the result and the error GBP gave', async () => {
    api.post.mockResolvedValueOnce({ data: { ok: true, error: null } });
    render(<PanelGbpWsVendedores />);
    const fila = await filaDe('Vendedora Inventada');

    fireEvent.click(within(fila).getByRole('button', { name: 'Probar conexión de Vendedora Inventada' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Conexión OK con el usuario de Vendedora Inventada');
    expect(api.post).toHaveBeenCalledWith('/gbp/ws-vendedores/3/probar');

    api.post.mockResolvedValueOnce({ data: { ok: false, error: 'GBP rechazó el usuario o la contraseña' } });
    fireEvent.click(within(fila).getByRole('button', { name: 'Probar conexión de Vendedora Inventada' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('GBP rechazó el usuario o la contraseña');
  });

  it('shows the server error when saving fails', async () => {
    api.post.mockRejectedValue({ response: { data: { error: { message: 'Ese vendedor ya tiene usuario de GBP' } } } });
    render(<PanelGbpWsVendedores />);
    await filaDe('Vendedora Inventada');
    fireEvent.click(screen.getByRole('button', { name: /Nuevo usuario/ }));
    fireEvent.change(screen.getByLabelText('Vendedor'), { target: { value: '8' } });
    fireEvent.change(screen.getByLabelText('Usuario de GBP'), { target: { value: 'ws.v8' } });
    fireEvent.change(screen.getByLabelText('Contraseña de GBP'), { target: { value: CLAVE } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Ese vendedor ya tiene usuario de GBP');
  });
  it('loads the Tienda Nube channel user with the seller its orders go with, once', async () => {
    const CANAL = { ...FILA, id: 9, canal: 'tiendanube', usuario: 'ws.tiendanube' };
    api.get.mockImplementation((url) =>
      Promise.resolve({ data: { '/gbp/ws-vendedores': [FILA], '/clientes/filtros/vendedores': VENDEDORES }[url] }),
    );
    api.post.mockResolvedValue({ data: CANAL });
    render(<PanelGbpWsVendedores />);
    await filaDe('Vendedora Inventada');

    fireEvent.click(screen.getByRole('button', { name: /Nuevo usuario/ }));
    fireEvent.change(screen.getByLabelText('Para'), { target: { value: 'tiendanube' } });
    // The channel may share a seller that already has its own user.
    const vendedor = screen.getByLabelText('Vendedor de los pedidos');
    expect(within(vendedor).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Elegí un vendedor',
      'Vendedora Inventada',
      'Vendedor Inventado',
    ]);
    fireEvent.change(vendedor, { target: { value: '7' } });
    fireEvent.change(screen.getByLabelText('Usuario de GBP'), { target: { value: 'ws.tiendanube' } });
    fireEvent.change(screen.getByLabelText('Contraseña de GBP'), { target: { value: CLAVE } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/gbp/ws-vendedores', {
        sm_id: 7,
        usuario: 'ws.tiendanube',
        password: CLAVE,
        canal: 'tiendanube',
      }),
    );
    const fila = await filaDe('Canal Tienda Nube');
    expect(within(fila).getByText('ws.tiendanube')).toBeInTheDocument();

    // Only one user per channel: it is no longer offered.
    fireEvent.click(screen.getByRole('button', { name: /Nuevo usuario/ }));
    expect(screen.queryByLabelText('Para')).toBeNull();
    expect(screen.getByLabelText('Vendedor')).toBeInTheDocument();
  });
});
