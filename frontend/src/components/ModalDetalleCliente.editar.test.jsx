/**
 * Editing a customer sends only the fields the user changed: each one sent is kept as a correction over GBP's value,
 * and the others may be old on a ficha left open. Invented customer.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import ModalDetalleCliente from './ModalDetalleCliente';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn() } }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => code === 'clientes.editar' }),
}));

const CLIENTE = {
  comp_id: 1, cust_id: 48213, cust_name: 'Electricidad Quiroga SRL', cust_email: 'viejo@example.com',
  cust_phone1: null, cust_cellphone: '222', cust_address: 'Calle 1', cust_city: 'Rosario', cust_zip: '2000',
};

describe('ModalDetalleCliente: editing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue({ data: [] });
    api.patch.mockResolvedValue({ data: CLIENTE });
  });

  async function abrir() {
    const user = userEvent.setup();
    render(<ModalDetalleCliente cliente={CLIENTE} onClose={vi.fn()} onActualizar={vi.fn()} />, { wrapper: MemoryRouter });
    await user.click(screen.getByRole('button', { name: /Editar/ }));
    return user;
  }

  it('sends only the changed fields, an emptied one included', async () => {
    const user = await abrir();
    const email = screen.getByDisplayValue('viejo@example.com');
    await user.clear(email);
    await user.type(email, 'nuevo@example.com');
    await user.clear(screen.getByDisplayValue('2000'));
    await user.click(screen.getByRole('button', { name: /Guardar/ }));

    await waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/clientes/48213?comp_id=1', { cust_email: 'nuevo@example.com', cust_zip: '' }),
    );
  });

  it('saving without a change sends no field', async () => {
    const user = await abrir();
    await user.click(screen.getByRole('button', { name: /Guardar/ }));

    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/clientes/48213?comp_id=1', {}));
  });
});
