import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import CrearEnOdoo from './CrearEnOdoo';

// "Crear en Odoo" from a Pricing context (WhatsApp chat, customer ficha), against the Odoo proxy contracts of
// odoo-calendario-tareas-estudio.md §8.3 (POST /odoo/calendario/eventos) and §8.4 (POST /odoo/tareas). Demo data.

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const permisos = { codigos: ['odoo.calendario_tareas'] };
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (c) => permisos.codigos.includes(c) }),
}));
// The logged-in person (setup.js mocks the store with user id 1).

const PROYECTOS = [
  { id: 3, nombre: 'Ventas', mis_abiertas: 2 },
  { id: 4, nombre: 'Postventa', mis_abiertas: 0 },
];
const CONTEXTO = {
  nombre: 'Seguir a Ferretería Sur',
  ruta: '/whatsapp?chat=77',
  custId: 4512,
  detalle: 'Chat de WhatsApp con Ferretería Sur (Ventas 1)',
};
const ENLACE = `${window.location.origin}/whatsapp?chat=77`;

const abrir = async (user) => {
  await user.click(screen.getByRole('button', { name: 'Crear en Odoo' }));
  return screen.findByRole('dialog', { name: 'Crear en Odoo' });
};

describe('CrearEnOdoo', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-09T15:20:00-03:00') });
    permisos.codigos = ['odoo.calendario_tareas', 'clientes.ver'];
    api.get.mockReset().mockImplementation((url) =>
      Promise.resolve({ data: url === '/odoo/tareas/proyectos' ? PROYECTOS : [] }),
    );
    api.post.mockReset().mockImplementation((url, body) => Promise.resolve({ status: 201, data: { id: 901, ...body } }));
  });

  it('creates a task pre-filled from the context, with the link back to Pricing and the customer', async () => {
    const user = userEvent.setup();
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);

    expect(screen.getByLabelText('Título')).toHaveValue('Seguir a Ferretería Sur');
    expect(screen.getByLabelText('Descripción')).toHaveValue(
      `Chat de WhatsApp con Ferretería Sur (Ventas 1)\nAbrir en Pricing: ${ENLACE}`,
    );
    await user.selectOptions(await screen.findByLabelText('Proyecto'), '4');
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }));

    expect(api.post).toHaveBeenCalledWith('/odoo/tareas', {
      proyecto_id: 4,
      nombre: 'Seguir a Ferretería Sur',
      asignados: [1],
      descripcion: `Chat de WhatsApp con Ferretería Sur (Ventas 1)\nAbrir en Pricing: ${ENLACE}`,
      cust_id: 4512,
      ref: '/whatsapp?chat=77',
    });
    expect(await screen.findByRole('status')).toHaveTextContent('Tarea creada en Odoo');
  });

  it('a task with a deadline sends it with its time zone', async () => {
    const user = userEvent.setup();
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);
    await user.selectOptions(await screen.findByLabelText('Proyecto'), '3');
    await user.type(screen.getByLabelText('Vence'), '2026-12-12T10:00');
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }));

    expect(api.post.mock.calls[0][1].vence).toBe(new Date('2026-12-12T10:00').toISOString());
  });

  it('creates an event, starting at the next full hour for one hour by default', async () => {
    const user = userEvent.setup();
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);
    await user.click(screen.getByRole('radio', { name: 'Evento' }));

    expect(screen.getByLabelText('Inicio')).toHaveValue('2026-12-09T16:00');
    expect(screen.getByLabelText('Fin')).toHaveValue('2026-12-09T17:00');
    await user.click(screen.getByRole('button', { name: 'Crear evento' }));

    expect(api.post).toHaveBeenCalledWith('/odoo/calendario/eventos', {
      nombre: 'Seguir a Ferretería Sur',
      inicio: new Date('2026-12-09T16:00').toISOString(),
      fin: new Date('2026-12-09T17:00').toISOString(),
      todo_el_dia: false,
      invitados: [],
      invitados_editan: false,
      descripcion: `Chat de WhatsApp con Ferretería Sur (Ventas 1)\nAbrir en Pricing: ${ENLACE}`,
      cust_id: 4512,
      ref: '/whatsapp?chat=77',
    });
    expect(await screen.findByRole('status')).toHaveTextContent('Evento creado en Odoo');
  });

  it("the organizer may let the attendees edit the event; it is off by default and tasks don't have it", async () => {
    const user = userEvent.setup();
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);

    expect(screen.queryByRole('switch', { name: 'Los invitados pueden editar' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Evento' }));
    const interruptor = screen.getByRole('switch', { name: 'Los invitados pueden editar' });
    expect(interruptor).not.toBeChecked();
    await user.click(interruptor);
    expect(interruptor).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Crear evento' }));

    expect(api.post.mock.calls[0][0]).toBe('/odoo/calendario/eventos');
    expect(api.post.mock.calls[0][1].invitados_editan).toBe(true);
  });

  it('an event ending before it starts is not sent', async () => {
    const user = userEvent.setup();
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);
    await user.click(screen.getByRole('radio', { name: 'Evento' }));
    await user.clear(screen.getByLabelText('Fin'));
    await user.type(screen.getByLabelText('Fin'), '2026-12-09T15:00');
    await user.click(screen.getByRole('button', { name: 'Crear evento' }));

    expect(api.post).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent('El fin tiene que ser después del inicio');
  });

  it("shows Odoo's own message when it refuses", async () => {
    const user = userEvent.setup();
    api.post.mockRejectedValueOnce({
      response: { status: 503, data: { error: { code: 'odoo', message: 'Odoo no responde, probá en un rato.' } } },
    });
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);
    await user.selectOptions(await screen.findByLabelText('Proyecto'), '3');
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Odoo no responde, probá en un rato.');
    expect(screen.getByRole('dialog', { name: 'Crear en Odoo' })).toBeInTheDocument();
  });

  it('without the link nor the customer, sends neither', async () => {
    const user = userEvent.setup();
    render(<CrearEnOdoo nombre="Llamar al proveedor" />);
    await abrir(user);
    expect(screen.getByLabelText('Descripción')).toHaveValue('');
    await user.selectOptions(await screen.findByLabelText('Proyecto'), '3');
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }));

    expect(api.post).toHaveBeenCalledWith('/odoo/tareas', { proyecto_id: 3, nombre: 'Llamar al proveedor', asignados: [1] });
  });

  it('without clientes.ver the record is not tied to the customer: no cust_id nor ref', async () => {
    const user = userEvent.setup();
    permisos.codigos = ['odoo.calendario_tareas'];
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);
    await user.selectOptions(await screen.findByLabelText('Proyecto'), '3');
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }));

    expect(api.post).toHaveBeenCalledWith('/odoo/tareas', {
      proyecto_id: 3,
      nombre: 'Seguir a Ferretería Sur',
      asignados: [1],
      descripcion: `Chat de WhatsApp con Ferretería Sur (Ventas 1)\nAbrir en Pricing: ${ENLACE}`,
    });
  });

  it("a 422 shows Pricing's validation messages, not a generic error", async () => {
    const user = userEvent.setup();
    api.post.mockRejectedValueOnce({
      response: { status: 422, data: { detail: [{ loc: ['body', 'nombre'], msg: 'Value error, El título es demasiado largo' }] } },
    });
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);
    await user.selectOptions(await screen.findByLabelText('Proyecto'), '3');
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/^El título es demasiado largo$/);
  });

  it('switching between task and event clears the previous error', async () => {
    const user = userEvent.setup();
    render(<CrearEnOdoo {...CONTEXTO} />);
    await abrir(user);
    await user.click(screen.getByRole('button', { name: 'Crear tarea' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Elegí el proyecto');

    await user.click(screen.getByRole('radio', { name: 'Evento' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('Escape closes only the Odoo dialog: it does not reach what contains it', async () => {
    const user = userEvent.setup();
    const alTeclear = vi.fn();
    render(
      <div onKeyDown={alTeclear}>
        <CrearEnOdoo {...CONTEXTO} />
      </div>,
    );
    const dialogo = await abrir(user);
    expect(dialogo).toHaveFocus();
    await user.keyboard('{Escape}');

    expect(screen.queryByRole('dialog', { name: 'Crear en Odoo' })).not.toBeInTheDocument();
    expect(alTeclear).not.toHaveBeenCalled();
  });

  it('without odoo.calendario_tareas there is no button', () => {
    permisos.codigos = [];
    render(<CrearEnOdoo {...CONTEXTO} />);
    expect(screen.queryByRole('button', { name: 'Crear en Odoo' })).not.toBeInTheDocument();
  });
});
