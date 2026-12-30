/**
 * Changing a customer takes a key of Odoo of one's own: every place that does it says so with the button that gets the
 * key, and keeps what the person had typed or was looking at. The card tells what still has to reach Odoo. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../../services/api';
import ModalDetalleCliente from '../ModalDetalleCliente';
import ClienteContacto from '../metricasMl/ClienteContacto';
import VincularWhatsapp from '../metricasMl/VincularWhatsapp';
import { VincularCliente } from '../llamadas/Vincular';
import VincularMail from '../mail/VincularMail';
import AccionesMasivas from '../mail/AccionesMasivas';
import ClientePanel from '../whatsappBandeja/ClientePanel';
import WhatsappNumeros from '../../pages/WhatsappNumeros';

vi.mock('../../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  rrhhAPI: {},
}));
vi.mock('../../hooks/useDebounce', () => ({ useDebounce: (v) => v }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (code) => ['clientes.editar', 'clientes.editar_contacto', 'whatsapp.vincular'].includes(code),
  }),
}));

const MENSAJE = 'Para cambiar los datos de un cliente necesitás tu clave de Odoo. Ahora no tenés una activa.';
const rechazo = (status, data) => Object.assign(new Error('http'), { response: { status, data } });
const sinClave = (problem = 'no_key') => rechazo(403, { codigo: 'sin_clave_odoo', detail: MENSAJE, problem });

const CLIENTE = { comp_id: 1, cust_id: 100, cust_name: 'Cliente Demo', cust_city: 'Rosario' };
const VENDEDOR = { sm_id: null, nombre: null, fuente: null, gbp_nombre: null, asignable: false };
const CHAT = {
  chat_id: 1, telefono: '5491100000001', nombre: 'José Demo', phone_id: 1, linea: 'Ventas', telefono_whatsapp: 'Ventas',
  estado: 'pendiente', volvio_a_escribir: false, ultimo_mensaje: '2026-12-03T13:42:00Z', cust_id: null, cliente: null,
  vendedor: VENDEDOR, nota: null, interno: null, sugerido_interno: false,
};
const RESPUESTAS = {
  '/whatsapp/numeros': [CHAT],
  '/whatsapp/numeros-para-vincular': { items: [CHAT], total: 1, conteos: { pendiente: 1 } },
  '/whatsapp/clientes': [{ cust_id: 100, cust_name: 'Cliente Demo' }],
  '/crm/llamadas/clientes': [{ cust_id: 100, nombre: 'Cliente Demo' }],
  '/mail/vincular/clientes': [{ id: 100, nombre: 'Cliente Demo' }],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => Promise.resolve({ data: RESPUESTAS[url] ?? [] }));
  const escribir = (url) => (url === '/clientes/alta/odoo-key' ? Promise.resolve({ data: null }) : Promise.reject(sinClave()));
  for (const metodo of ['post', 'patch', 'put', 'delete']) api[metodo].mockImplementation(escribir);
});

const buscarYElegir = async (user, caja, opcion) => {
  await user.type(await screen.findByRole(caja.role ?? 'textbox', { name: caja.name }), 'demo');
  await user.click(await screen.findByRole('button', { name: opcion }));
};
const LUGARES = [
  ['la ficha', <ModalDetalleCliente key="f" cliente={CLIENTE} onClose={vi.fn()} onActualizar={vi.fn()} />, async (user) => {
    await user.click(screen.getByRole('button', { name: 'Editar' }));
    await user.type(screen.getByDisplayValue('Rosario'), ' Sur');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));
  }],
  ['los contactos', <ClienteContacto key="c" row={{ codigo: '100', vendedor_cliente: VENDEDOR }} onChange={vi.fn()} />, async (user) => {
    await user.type(screen.getByRole('textbox', { name: 'Nuevo contacto' }), '1122223333');
    await user.click(screen.getByRole('button', { name: 'Agregar' }));
  }],
  ['vincular un número al cliente', <VincularWhatsapp key="v" cust="100" onChange={vi.fn()} />, (user) =>
    buscarYElegir(user, { role: 'searchbox', name: /Buscar número/ }, 'Vincular +5491100000001')],
  ['una llamada', <VincularCliente key="l" numero="1122223333" onVinculado={vi.fn()} />, async (user) => {
    await user.click(screen.getByRole('button', { name: 'Vincular a un cliente' }));
    await buscarYElegir(user, { name: 'Nombre del cliente' }, /Cliente Demo/);
  }],
  ['un mail', <VincularMail key="m" mensaje={{ id: 5, contraparte: 'demo@example.com' }} onVinculado={vi.fn()} />, async (user) => {
    await user.click(screen.getByRole('button', { name: 'Vincular' }));
    await buscarYElegir(user, { name: 'Buscar cliente' }, /Cliente Demo/);
  }],
  ['varios mails', <AccionesMasivas key="a" ids={[1, 2]} buzonUnico={1} puedeVincular onHecho={vi.fn()} onLimpiar={vi.fn()} />, async (user) => {
    await user.click(screen.getByRole('button', { name: 'Vincular a cliente' }));
    await buscarYElegir(user, { name: /cliente/i }, /Cliente Demo/);
  }],
  ['el chat', <ClientePanel key="p" detalle={{ chat: CHAT, cliente: null, otros_chats: [] }} ahora={new Date('2026-12-03T15:00:00Z')} onCambio={vi.fn()} onElegir={vi.fn()} onRevisar={vi.fn()} abierto />, (user) =>
    buscarYElegir(user, { role: 'searchbox', name: /cliente/i }, /Cliente Demo/)],
  ['Números para vincular', <WhatsappNumeros key="n" />, async (user) => {
    await user.click(await screen.findByRole('button', { name: /^Vincular/ }));
    await buscarYElegir(user, { role: 'searchbox', name: /Buscar cliente/i }, /Cliente Demo/);
  }],
];

describe('without an Odoo key of their own', () => {
  it.each(LUGARES)('%s says it and gets the key there', async (_lugar, pantalla, cambiar) => {
    const user = userEvent.setup();
    render(pantalla, { wrapper: MemoryRouter });
    await cambiar(user);

    expect(await screen.findByText(MENSAJE)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Activar mi clave' }));
    expect(api.post).toHaveBeenLastCalledWith('/clientes/alta/odoo-key');
    expect(await screen.findByText(/ya está activa: volvé a intentarlo/)).toBeInTheDocument();
  });

  it('what was typed on the card stays, and is sent again', async () => {
    const user = userEvent.setup();
    render(LUGARES[0][1], { wrapper: MemoryRouter });
    await LUGARES[0][2](user);
    await screen.findByText(MENSAJE);
    expect(screen.getByDisplayValue('Rosario Sur')).toBeInTheDocument();
    api.patch.mockResolvedValue({ data: CLIENTE });
    await user.click(screen.getByRole('button', { name: 'Guardar' }));
    expect(api.patch).toHaveBeenLastCalledWith('/clientes/100?comp_id=1', { cust_city: 'Rosario Sur' });
    expect(await screen.findByText('Cliente actualizado correctamente')).toBeInTheDocument();
    expect(screen.queryByText(MENSAJE)).not.toBeInTheDocument();
  });

  it('who lacks the permission that gives the key has no button', async () => {
    api.patch.mockRejectedValue(sinClave('no_permission'));
    const user = userEvent.setup();
    render(LUGARES[0][1], { wrapper: MemoryRouter });
    await LUGARES[0][2](user);
    expect(await screen.findByText(MENSAJE)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Activar mi clave' })).not.toBeInTheDocument();
  });

  it('says why the key could not be got', async () => {
    api.post.mockRejectedValue(rechazo(503, { codigo: 'clave_odoo_no_emitida', detail: 'Probá en unos minutos.' }));
    const user = userEvent.setup();
    render(LUGARES[0][1], { wrapper: MemoryRouter });
    await LUGARES[0][2](user);
    await user.click(await screen.findByRole('button', { name: 'Activar mi clave' }));
    expect(await screen.findByText('Probá en unos minutos.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Activar mi clave' })).toBeEnabled();
  });
});

describe('what still has to reach Odoo, on the card', () => {
  const espera = (what, extra) => ({ what, by: 'Ana Demo', without_key: false, can_take: false, ...extra });
  const ficha = (waiting_changes, onActualizar = vi.fn()) =>
    render(<ModalDetalleCliente cliente={{ ...CLIENTE, waiting_changes }} onClose={vi.fn()} onActualizar={onActualizar} />, {
      wrapper: MemoryRouter,
    });

  it('nothing is shown when nothing waits', () => {
    ficha([]);
    expect(screen.queryByText(/Falta pasar a Odoo/)).not.toBeInTheDocument();
  });

  it('tells what and whose, and only who may take it has the button', () => {
    ficha([
      espera('city'),
      espera('zip'),
      espera('phone', { by: 'Beto Demo', without_key: true }),
      espera('creation', { by: null, without_key: true }),
      espera('email', { needs_admin: true }),
    ]);
    expect(screen.getAllByText(/Falta pasar a Odoo/).map((p) => p.textContent)).toEqual([
      'Falta pasar a Odoo: ciudad, código postal. Lo hizo Ana Demo y pasa solo, a su nombre.',
      'Falta pasar a Odoo: teléfono. Lo hizo Beto Demo y espera porque ya no tiene su clave o su permiso de Odoo.',
      'Falta pasar a Odoo: el cliente nuevo. Lo hizo alguien que ya no está en Pricing y espera porque ya no tiene su clave o su permiso de Odoo.',
      'Falta pasar a Odoo: email. Lo hizo Ana Demo y no pasa solo: el contacto tiene un usuario de Odoo, lo cambia un administrador en Odoo.',
    ]);
    expect(screen.queryByRole('button', { name: 'Pasarlo a mi nombre' })).not.toBeInTheDocument();
  });

  it('is taken in the name of who presses, and the card shows what is left', async () => {
    const quedan = [espera('city', { by: 'Yo Demo' })];
    api.post.mockResolvedValue({ data: quedan });
    const onActualizar = vi.fn();
    ficha([espera('city', { without_key: true, can_take: true })], onActualizar);
    await userEvent.click(screen.getByRole('button', { name: 'Pasarlo a mi nombre' }));
    expect(api.post).toHaveBeenCalledWith('/clientes/100/waiting-changes/take');
    await waitFor(() => expect(onActualizar).toHaveBeenCalledWith({ ...CLIENTE, waiting_changes: quedan }));
  });

  it.each([
    [sinClave(), MENSAJE],
    [rechazo(409, { error: { message: 'Otra persona lo acaba de pasar a su nombre.' } }), 'Otra persona lo acaba de pasar a su nombre.'],
  ])('says why it could not be taken', async (error, texto) => {
    api.post.mockRejectedValue(error);
    ficha([espera('city', { without_key: true, can_take: true })]);
    await userEvent.click(screen.getByRole('button', { name: 'Pasarlo a mi nombre' }));
    expect(await screen.findByText(texto)).toBeInTheDocument();
  });
});
