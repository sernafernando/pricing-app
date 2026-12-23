/**
 * Admin > Usuarios: which GBP vendedor a Pricing user is (usuario-vendedor S1, S4). The choices come from
 * `GET /usuarios/vendedores`, searchable; choosing one (or "Sin vendedor") saves it with
 * `PUT /usuarios/{id}/vendedor`. Without `usuarios.vincular_vendedor` (403) the section hides itself.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import VendedorGbp from './VendedorGbp';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));

const OPCIONES = [
  { sm_id: 6, nombre: 'Vendedor Dos' },
  { sm_id: 5, nombre: 'Vendedora Uno' },
  { sm_id: 9, nombre: 'Zoe Ventas' },
];
const ANA = { id: 7, nombre: 'Ana Pérez', sm_id: null, vendedor: null };

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: OPCIONES });
});

const opciones = () => screen.getAllByRole('option').map((o) => o.textContent);

describe('VendedorGbp', () => {
  it('links the user to the chosen vendedor and hands back the saved user', async () => {
    const user = userEvent.setup();
    const onGuardado = vi.fn();
    api.put.mockResolvedValue({ data: { ...ANA, sm_id: 5, vendedor: 'Vendedora Uno' } });
    render(<VendedorGbp usuario={ANA} onGuardado={onGuardado} />);
    const select = await screen.findByRole('combobox', { name: 'Vendedor de GBP' });
    expect(api.get).toHaveBeenCalledWith('/usuarios/vendedores');
    expect(select).toHaveValue('');
    expect(opciones()).toEqual(['Sin vendedor', 'Vendedor Dos', 'Vendedora Uno', 'Zoe Ventas']);
    await user.selectOptions(select, '5');
    expect(api.put).toHaveBeenCalledWith('/usuarios/7/vendedor', { sm_id: 5 });
    await waitFor(() => expect(onGuardado).toHaveBeenCalledWith({ ...ANA, sm_id: 5, vendedor: 'Vendedora Uno' }));
  });

  it('the search narrows the choices but keeps the current one, and "Sin vendedor" unlinks', async () => {
    const user = userEvent.setup();
    const ligada = { ...ANA, sm_id: 6, vendedor: 'Vendedor Dos' };
    api.put.mockResolvedValue({ data: ANA });
    render(<VendedorGbp usuario={ligada} onGuardado={vi.fn()} />);
    const select = await screen.findByRole('combobox', { name: 'Vendedor de GBP' });
    expect(select).toHaveValue('6');
    await user.type(screen.getByPlaceholderText('Buscar vendedor...'), 'zoe');
    expect(opciones()).toEqual(['Sin vendedor', 'Vendedor Dos', 'Zoe Ventas']);
    await user.selectOptions(select, '');
    expect(api.put).toHaveBeenCalledWith('/usuarios/7/vendedor', { sm_id: null });
  });

  it('says why a save failed', async () => {
    const user = userEvent.setup();
    api.put.mockRejectedValue({ response: { data: { detail: 'Vendedor inexistente, deshabilitado o genérico' } } });
    render(<VendedorGbp usuario={ANA} onGuardado={vi.fn()} />);
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Vendedor de GBP' }), '9');
    expect(await screen.findByRole('alert')).toHaveTextContent('Vendedor inexistente, deshabilitado o genérico');
  });

  it('hides itself without the permission', async () => {
    api.get.mockRejectedValue({ response: { status: 403 } });
    const { container } = render(<VendedorGbp usuario={ANA} onGuardado={vi.fn()} />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
