/**
 * The customer's ficha links to his newest WhatsApp chat the user may read ("que todo tenga que ver con todo"): only
 * with `whatsapp.ver` and only when he has one, found with the same request as the Métricas Clientes ranking
 * (`POST /whatsapp/chats/de-clientes`). Invented customer.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import ModalDetalleCliente from './ModalDetalleCliente';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const CLIENTE = { comp_id: 1, cust_id: 48213, cust_name: 'Electricidad Quiroga SRL' };

function ficha() {
  render(<ModalDetalleCliente cliente={CLIENTE} onClose={vi.fn()} onActualizar={vi.fn()} />, { wrapper: MemoryRouter });
}

beforeEach(() => {
  perms.granted = ['whatsapp.ver'];
  api.post.mockReset();
  api.post.mockResolvedValue({ data: { chats: { 48213: 7 } } });
});

describe('ModalDetalleCliente WhatsApp link', () => {
  it("links to the customer's newest readable chat", async () => {
    ficha();
    expect(await screen.findByRole('link', { name: /Chats de WhatsApp/ })).toHaveAttribute('href', '/whatsapp?chat=7');
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/de-clientes', { cust_ids: [48213] });
  });

  it('shows nothing when the customer has no chat the user may read', async () => {
    api.post.mockResolvedValue({ data: { chats: {} } });
    ficha();
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(screen.queryByRole('link', { name: /Chats de WhatsApp/ })).not.toBeInTheDocument();
  });

  it('neither asks nor links without whatsapp.ver', () => {
    perms.granted = [];
    ficha();
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.queryByRole('link', { name: /Chats de WhatsApp/ })).not.toBeInTheDocument();
  });
});

describe('ModalDetalleCliente Editar', () => {
  // Editing the main data (PATCH /clientes/{id}) asks clientes.editar on the backend: the button follows it.
  it('shows Editar with clientes.editar', () => {
    perms.granted = ['clientes.editar'];
    ficha();
    expect(screen.getByRole('button', { name: /Editar/ })).toBeInTheDocument();
  });

  it('hides Editar without clientes.editar', () => {
    perms.granted = [];
    ficha();
    expect(screen.queryByRole('button', { name: /Editar/ })).not.toBeInTheDocument();
  });

  it("shows the customer's seller in Pricing over GBP's, and its own seller hands it over", async () => {
    perms.granted = [];
    const vendedor = { sm_id: 6, nombre: 'Vendedor Dos', fuente: 'pricing', gbp_sm_id: 99, gbp_nombre: 'Pricing', asignable: true };
    api.get.mockResolvedValue({ data: [{ sm_id: 6, nombre: 'Vendedor Dos' }, { sm_id: 5, nombre: 'Vendedora Uno' }] });
    api.put.mockResolvedValue({ data: { telefonos: [], emails: [], vendedor: { ...vendedor, sm_id: 5, nombre: 'Vendedora Uno', asignable: false } } });
    render(
      <ModalDetalleCliente cliente={{ ...CLIENTE, sm_name: 'Pricing', vendedor_cliente: vendedor }} onClose={vi.fn()} onActualizar={vi.fn()} />,
      { wrapper: MemoryRouter },
    );

    expect(screen.getByText('Asignado en Pricing · en GBP: Pricing')).toBeInTheDocument();
    const select = await screen.findByRole('combobox', { name: 'Vendedor del cliente' });
    await within(select).findByRole('option', { name: 'Vendedora Uno' });
    await userEvent.selectOptions(select, '5');

    expect(api.put).toHaveBeenCalledWith('/clientes/48213/vendedor', { sm_id: 5 });
    // The answer is shown and, no longer theirs, it cannot be changed again.
    await waitFor(() => expect(screen.queryByRole('combobox', { name: 'Vendedor del cliente' })).toBeNull());
    expect(screen.getByText('Vendedora Uno')).toBeInTheDocument();
  });
});

describe('ModalDetalleCliente fiscal condition', () => {
  const conCondicion = (enGbp) =>
    render(
      <ModalDetalleCliente
        cliente={{ ...CLIENTE, fc_desc: 'Consumidor Final', condicion_en_gbp: enGbp }}
        onClose={vi.fn()}
        onActualizar={vi.fn()}
      />,
      { wrapper: MemoryRouter },
    );

  it('says what GBP has when ours stands over it, and where to correct it', () => {
    conCondicion('IVA Responsable Inscripto');
    expect(screen.getByText('Consumidor Final')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'En GBP figura como IVA Responsable Inscripto. Corregilo en GBP: sus facturas usan ese dato.',
    );
  });

  it('says nothing when GBP agrees', () => {
    conCondicion(null);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});
