/**
 * cargador-clientes S9a: "Nuevo cliente" in Clientes, only with clientes.crear. After creating, the list reloads and
 * the new customer's card opens from the modal's link (the existing `?cliente=` ficha). Fictional demo data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import Clientes from './Clientes';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const OPCIONES = {
  tipos_documento: ['DNI', 'CUIT', 'CUIL'],
  condiciones_fiscales: [{ fc_id: 2, fc_desc: 'Consumidor Final' }],
  provincias: [{ state_id: 1, state_desc: 'Buenos Aires' }],
  condicion_fiscal_dni: 2,
  habilitada: true,
  // The creator's own seller, fixed (gbp-ws-vendedores S1).
  vendedores: [{ sm_id: 7, nombre: 'Vendedora Prueba' }],
  vendedor: { sm_id: 7, nombre: 'Vendedora Prueba' },
  vendedor_editable: false,
};
const FICHA = { cust_id: 90001, comp_id: 1, cust_name: 'Ana Prueba' };

beforeEach(() => {
  perms.granted = [];
  api.get.mockReset().mockImplementation((url) => {
    if (url === '/clientes/campos-disponibles') return Promise.resolve({ data: { campos: [] } });
    if (url === '/clientes/alta/opciones') return Promise.resolve({ data: OPCIONES });
    if (url === '/clientes/alta/buscar') return Promise.resolve({ data: { documento: '30111222', existentes: [] } });
    if (url.startsWith('/clientes/90001')) return Promise.resolve({ data: FICHA });
    if (url.startsWith('/clientes?')) return Promise.resolve({ data: { clientes: [], total: 0, total_pages: 0 } });
    return Promise.resolve({ data: [] });
  });
  api.post.mockReset().mockResolvedValue({
    status: 201,
    data: { cust_id: 90001, nombre: 'Ana Prueba', documento: '30111222', odoo_estado: 'creado' },
  });
});

const renderClientes = () =>
  render(
    <MemoryRouter>
      <Clientes />
    </MemoryRouter>,
  );

const listados = () => api.get.mock.calls.filter(([url]) => url.startsWith('/clientes?')).length;

describe('Clientes: "Nuevo cliente"', () => {
  it('is not offered without clientes.crear, and Exportar still is', async () => {
    perms.granted = ['clientes.ver'];
    renderClientes();
    await screen.findByRole('heading', { name: 'Clientes' });
    expect(screen.queryByRole('button', { name: 'Nuevo cliente' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Exportar' })).toBeInTheDocument();
  });

  it('creates a customer, reloads the list and opens the new card', async () => {
    perms.granted = ['clientes.ver', 'clientes.crear'];
    const user = userEvent.setup();
    renderClientes();
    await user.click(await screen.findByRole('button', { name: 'Nuevo cliente' }));

    await user.type(await screen.findByLabelText('Número de documento'), '30111222');
    await user.click(screen.getByRole('button', { name: 'Buscar' }));
    await user.type(await screen.findByLabelText('Nombre'), 'Ana Prueba');
    const antes = listados();
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));

    expect(await screen.findByText(/N° 90001/)).toBeInTheDocument();
    expect(listados()).toBe(antes + 1);

    await user.click(screen.getByRole('link', { name: 'Ver ficha' }));
    expect(api.get).toHaveBeenCalledWith('/clientes/90001?comp_id=1');
    expect(screen.queryByRole('heading', { name: 'Nuevo cliente' })).toBeNull();
  });
});
