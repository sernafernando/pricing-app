/**
 * A customer's contact data and vendedor in the Clientes detail (vpf-vendedores-multi PR3): GBP's values first, ours
 * (manual / WhatsApp) after them, each with its source; adding and removing ours needs `clientes.editar_contacto`;
 * the vendedor in Pricing (over GBP's, owner 17/12) is changed when the backend says this user may (`asignable`:
 * `clientes.asignar_vendedor`, or their own customer); only the permission may remove it. Nothing is written
 * to GBP: every change goes to Pricing's own endpoints and the view takes their answer.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import ClienteContacto from './ClienteContacto';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn(), put: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const generico = { sm_id: 5, nombre: 'Vendedora Uno', fuente: 'pricing', gbp_sm_id: 10, gbp_nombre: 'Vendedor ML', asignable: true };
const ROW = {
  codigo: '100',
  nombre: 'CLIENTE A',
  telefonos: [
    { id: null, valor: '0000-0000', fuente: 'gbp' },
    { id: 7, valor: '11 2345-6789', fuente: 'whatsapp' },
  ],
  emails: [{ id: null, valor: 'cliente.a@example.com', fuente: 'gbp' }],
  vendedor_cliente: generico,
};
// What `/clientes/asignacion/vendedores` answers: only who can be assigned.
const VENDEDORES = [
  { sm_id: 6, nombre: 'Vendedor Dos' },
  { sm_id: 5, nombre: 'Vendedora Uno' },
];

beforeEach(() => {
  perms.granted = [];
  for (const fn of [api.get, api.post, api.delete, api.put]) fn.mockReset();
  api.get.mockResolvedValue({ data: VENDEDORES });
});

const lista = (name) => within(screen.getByRole('list', { name })).getAllByRole('listitem').map((li) => li.textContent);

describe('ClienteContacto', () => {
  it('lists every phone and email with its source, GBP first; read-only without the permissions', () => {
    // Without the permissions, and not their customer: the backend answers asignable false.
    render(<ClienteContacto row={{ ...ROW, vendedor_cliente: { ...generico, asignable: false } }} onChange={vi.fn()} />);
    expect(lista('Teléfonos')).toEqual(['0000-0000GBP', '11 2345-6789WhatsApp']);
    expect(lista('Emails')).toEqual(['cliente.a@example.comGBP']);
    expect(screen.getByText('Vendedora Uno')).toBeInTheDocument();
    expect(screen.getByText('Asignado en Pricing · en GBP: Vendedor ML')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Agregar/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Quitar/ })).toBeNull();
    expect(screen.queryByRole('combobox', { name: 'Vendedor del cliente' })).toBeNull();
  });

  it('adds a contact to Pricing and takes the answer; GBP ones cannot be removed', async () => {
    perms.granted = ['clientes.editar_contacto'];
    const datos = { telefonos: ROW.telefonos, emails: [...ROW.emails, { id: 8, valor: 'compras@example.com', fuente: 'manual' }], vendedor: generico };
    api.post.mockResolvedValue({ data: datos });
    const onChange = vi.fn();
    render(<ClienteContacto row={ROW} onChange={onChange} />);
    // Only ours can be removed.
    expect(screen.getAllByRole('button', { name: /^Quitar/ }).map((b) => b.getAttribute('aria-label'))).toEqual([
      'Quitar 11 2345-6789',
    ]);
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Tipo de contacto' }), 'email');
    await userEvent.type(screen.getByRole('textbox', { name: 'Nuevo contacto' }), 'compras@example.com');
    await userEvent.click(screen.getByRole('button', { name: 'Agregar' }));
    expect(api.post).toHaveBeenCalledWith('/clientes/100/contactos', { tipo: 'email', valor: 'compras@example.com' });
    expect(onChange).toHaveBeenCalledWith(datos);
    expect(screen.getByRole('textbox', { name: 'Nuevo contacto' })).toHaveValue('');
  });

  it("removes one of ours and says why a write was refused", async () => {
    perms.granted = ['clientes.editar_contacto'];
    const datos = { telefonos: [ROW.telefonos[0]], emails: ROW.emails, vendedor: generico };
    api.delete.mockResolvedValue({ data: datos });
    const onChange = vi.fn();
    render(<ClienteContacto row={ROW} onChange={onChange} />);
    await userEvent.click(screen.getByRole('button', { name: 'Quitar 11 2345-6789' }));
    expect(api.delete).toHaveBeenCalledWith('/clientes/100/contactos/7');
    expect(onChange).toHaveBeenCalledWith(datos);

    // The API's error envelope (app/core/exceptions.py): `{error: {code, message}}`.
    api.post.mockRejectedValue({ response: { status: 409, data: { error: { code: 'HTTP_409', message: 'El cliente ya tiene ese dato' } } } });
    await userEvent.type(screen.getByRole('textbox', { name: 'Nuevo contacto' }), '0000-0000');
    await userEvent.click(screen.getByRole('button', { name: 'Agregar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('El cliente ya tiene ese dato');
  });

  it('assigns the vendedor over a generic GBP one, among those the backend lists', async () => {
    perms.granted = ['clientes.asignar_vendedor'];
    const datos = { telefonos: ROW.telefonos, emails: ROW.emails, vendedor: { ...generico, sm_id: 6, nombre: 'Vendedor Dos' } };
    api.put.mockResolvedValue({ data: datos });
    const onChange = vi.fn();
    render(<ClienteContacto row={ROW} onChange={onChange} />);
    const select = await screen.findByRole('combobox', { name: 'Vendedor del cliente' });
    await within(select).findByRole('option', { name: 'Vendedor Dos' });
    expect(api.get).toHaveBeenCalledWith('/clientes/asignacion/vendedores');
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Sin asignar', 'Vendedor Dos', 'Vendedora Uno']);
    expect(select).toHaveValue('5');
    let responder;
    api.put.mockReturnValueOnce(new Promise((resolve) => (responder = resolve)));
    await userEvent.selectOptions(select, '6');
    expect(api.put).toHaveBeenCalledWith('/clientes/100/vendedor', { sm_id: 6 });
    // While it saves, no second change can be sent.
    expect(select).toBeDisabled();
    responder({ data: datos });
    await waitFor(() => expect(select).toBeEnabled());
    expect(onChange).toHaveBeenCalledWith(datos);
    await userEvent.selectOptions(select, '');
    expect(api.put).toHaveBeenLastCalledWith('/clientes/100/vendedor', { sm_id: null });
  });

  it('the assigned vendedor stays a choice when it is no longer listed (disabled)', async () => {
    perms.granted = ['clientes.asignar_vendedor'];
    const row = { ...ROW, vendedor_cliente: { ...generico, sm_id: 7, nombre: 'Vendedor Baja' } };
    render(<ClienteContacto row={row} onChange={vi.fn()} />);
    const select = await screen.findByRole('combobox', { name: 'Vendedor del cliente' });
    await within(select).findByRole('option', { name: 'Vendedor Dos' });
    expect(select).toHaveValue('7');
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Sin asignar',
      'Vendedor Dos',
      'Vendedora Uno',
      'Vendedor Baja (no disponible)',
    ]);
  });

  it("the customer's own seller hands it to another without the permission, and cannot remove it", async () => {
    const propio = { ...generico, fuente: 'gbp', gbp_sm_id: 5, gbp_nombre: 'Vendedora Uno', asignable: true };
    api.put.mockResolvedValue({ data: { telefonos: [], emails: [], vendedor: { ...propio, sm_id: 6, asignable: false } } });
    render(<ClienteContacto row={{ ...ROW, vendedor_cliente: propio }} onChange={vi.fn()} />);
    const select = await screen.findByRole('combobox', { name: 'Vendedor del cliente' });
    await within(select).findByRole('option', { name: 'Vendedor Dos' });
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Vendedor Dos', 'Vendedora Uno']);
    await userEvent.selectOptions(select, '6');
    expect(api.put).toHaveBeenCalledWith('/clientes/100/vendedor', { sm_id: 6 });
  });

  it("a vendedor the backend says this user may not change is shown, with no selector", () => {
    perms.granted = ['clientes.asignar_vendedor'];
    const row = { ...ROW, vendedor_cliente: { sm_id: 5, nombre: 'Vendedora Uno', fuente: 'gbp', gbp_sm_id: 5, gbp_nombre: 'Vendedora Uno', asignable: false } };
    const { unmount } = render(<ClienteContacto row={row} onChange={vi.fn()} />);
    expect(screen.getByText('De GBP')).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Vendedor del cliente' })).toBeNull();
    unmount();
    // Nothing assigned over a generic one: GBP's is named, once.
    const libre = { ...ROW, vendedor_cliente: { ...generico, sm_id: null, nombre: null, fuente: null } };
    render(<ClienteContacto row={libre} onChange={vi.fn()} />);
    expect(screen.getByText('En GBP: Vendedor ML (genérico)')).toBeInTheDocument();
  });

  it('a customer outside our GBP mirror shows its GBP data only, nothing to edit', () => {
    perms.granted = ['clientes.editar_contacto', 'clientes.asignar_vendedor'];
    render(<ClienteContacto row={{ codigo: null, nombre: 'SIN CODIGO', telefonos: [], emails: [], vendedor_cliente: null }} onChange={vi.fn()} />);
    expect(screen.getByText('Sin datos de GBP para este cliente')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Agregar' })).toBeNull();
  });

  it('offers the WhatsApp linker only with whatsapp.vincular, and takes its answer', async () => {
    const { unmount } = render(<ClienteContacto row={ROW} onChange={vi.fn()} />);
    expect(screen.queryByRole('searchbox', { name: 'Buscar número o nombre de WhatsApp' })).toBeNull();
    unmount();
    perms.granted = ['whatsapp.vincular'];
    const datos = { telefonos: [...ROW.telefonos, { id: 9, valor: '+5491100000001', fuente: 'whatsapp' }], emails: ROW.emails, vendedor: generico };
    api.get.mockResolvedValue({ data: [{ chat_id: 1, telefono: '5491100000001', nombre: 'José', telefono_whatsapp: 'Ventas', estado: 'pendiente' }] });
    api.post.mockResolvedValue({ data: { numero: {}, cliente: datos } });
    const onChange = vi.fn();
    render(<ClienteContacto row={ROW} onChange={onChange} />);
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar número o nombre de WhatsApp' }), 'jose');
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 100 });
    expect(onChange).toHaveBeenCalledWith(datos);
  });
});
