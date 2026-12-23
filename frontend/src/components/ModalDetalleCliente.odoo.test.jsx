import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ModalDetalleCliente from './ModalDetalleCliente';

// The customer ficha's "Crear en Odoo": pre-filled with the customer and its link back (`/clientes?cliente=`).

vi.mock('../services/api', () => ({
  default: { get: vi.fn().mockResolvedValue({ data: [{ id: 3, nombre: 'Ventas', mis_abiertas: 0 }] }), patch: vi.fn() },
}));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (c) => c === 'odoo.calendario_tareas' }),
}));

describe('ModalDetalleCliente: Crear en Odoo', () => {
  it('pre-fills the customer and the link back to its ficha', async () => {
    const user = userEvent.setup();
    render(<ModalDetalleCliente cliente={{ cust_id: 4512, comp_id: 1, cust_name: 'Ferretería Sur' }} onClose={vi.fn()} />);
    await user.click(screen.getByRole('button', { name: 'Crear en Odoo' }));

    expect(await screen.findByLabelText('Título')).toHaveValue('Seguir a Ferretería Sur');
    expect(screen.getByLabelText('Descripción')).toHaveValue(
      `Cliente 4512 Ferretería Sur\nAbrir en Pricing: ${window.location.origin}/clientes?cliente=4512`,
    );
  });
});
