/**
 * Calendario (Odoo P5 frontend, study §8.3): month, week and day views of the person's Odoo events, created, edited,
 * deleted and moved through `/odoo/calendario/eventos` (mocked here), and the team view behind `odoo.ver_equipo`.
 * dnd-kit gestures do not run in jsdom: `DndContext` is mocked to capture the screen's real `onDragEnd`, which is then
 * called with the ids a drop would give (same approach as TicketsBoard.test.jsx). Invented names.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import api from '../services/api';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import OdooCalendario from './OdooCalendario';

// The people pickers' route, pinned against the backend router below: the page once called `/odoo/personas`, a route
// that never existed, and its 404 left every picker silently empty.
const PERSONAS_URL = '/odoo/calendario/personas';
const ROUTER = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../backend/app/routers/odoo_calendario.py');

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: ['odoo.calendario_tareas'] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));
const dnd = vi.hoisted(() => ({ onDragEnd: null }));
vi.mock('@dnd-kit/core', async (importOriginal) => {
  const real = await importOriginal();
  return {
    ...real,
    DndContext: ({ onDragEnd, children }) => {
      dnd.onDragEnd = onDragEnd;
      return children;
    },
  };
});

const PERSONAS = [
  { usuario_id: 5, nombre: 'Ana Gómez' },
  { usuario_id: 7, nombre: 'Carla Méndez' },
];
const evento = (extra) => ({
  todo_el_dia: false,
  organizador: { usuario_id: 5, nombre: 'Ana Gómez' },
  invitados: [],
  ubicacion: null,
  descripcion: null,
  privado: false,
  recurrente: false,
  cust_id: null,
  ref: null,
  invitados_editan: false,
  puede_editar: true,
  puede_borrar: true,
  ...extra,
});
// Wednesday 9/12 10:00-11:30 in Buenos Aires.
const VISITA = evento({
  id: 1,
  nombre: 'Visita Quiroga',
  inicio: '2026-12-09T13:00:00Z',
  fin: '2026-12-09T14:30:00Z',
  ubicacion: 'Av. Corrientes 1234',
  descripcion: 'Llevar catálogo',
  invitados: [
    { usuario_id: 5, nombre: 'Ana Gómez', estado: 'accepted' },
    { usuario_id: null, nombre: 'Martín Quiroga', estado: 'needsAction' },
  ],
});
const INVENTARIO = evento({
  id: 2,
  nombre: 'Inventario',
  inicio: '2026-12-11',
  fin: '2026-12-11',
  todo_el_dia: true,
  organizador: { usuario_id: 7, nombre: 'Carla Méndez' },
  puede_editar: false,
  puede_borrar: false,
});

// A birthday the system operator keeps in Odoo (L-cumple): read-only, everyone sees it.
const CUMPLE = evento({
  id: 900,
  nombre: 'Cumpleaños: Laura Demo',
  inicio: '2026-12-10T08:00:00Z',
  fin: '2026-12-10T18:00:00Z',
  todo_el_dia: true,
  organizador: null,
  puede_editar: false,
  puede_borrar: false,
});

let eventos;
let cumples;
function respuestas() {
  api.get.mockImplementation((url) => {
    if (url === '/odoo/calendario/eventos') return Promise.resolve({ data: eventos });
    if (url === '/odoo/calendario/cumpleanos') return Promise.resolve({ data: cumples });
    if (url === PERSONAS_URL) return Promise.resolve({ data: PERSONAS });
    return Promise.reject(new Error(url));
  });
}
const pedidosEventos = () => api.get.mock.calls.filter(([url]) => url === '/odoo/calendario/eventos').map(([, c]) => c.params);
const pedidosCumples = () => api.get.mock.calls.filter(([url]) => url === '/odoo/calendario/cumpleanos').map(([, c]) => c.params);
// The app-wide handler's shape for 403/404/422/503 (study §8.3, corrected 16:35).
const falla = (status, message) =>
  Object.assign(new Error(String(status)), { response: { status, data: { error: { code: `http_${status}`, message } } } });

function Donde() {
  const { search } = useLocation();
  return <output aria-label="Ruta">{search}</output>;
}

async function abrir(query = 'fecha=2026-12-09&vista=semana', pedidos = pedidosEventos) {
  const user = userEvent.setup();
  render(
    <MemoryRouter initialEntries={[`/calendario?${query}`]}>
      <OdooCalendario />
      <Donde />
    </MemoryRouter>,
  );
  await waitFor(() => expect(pedidos().length).toBeGreaterThan(0));
  return user;
}
const columna = (nombre) => screen.getByRole('group', { name: nombre });
// ModalTesla has no dialog role: the modal is found by its title.
const dialogo = async (titulo) => (await screen.findByRole('heading', { name: titulo })).closest('.modal-tesla');
const sinDialogo = () => expect(document.querySelector('.modal-tesla')).toBeNull();

beforeEach(() => {
  perms.granted = ['odoo.calendario_tareas'];
  eventos = [VISITA, INVENTARIO];
  cumples = [];
  localStorage.clear();
  dnd.onDragEnd = null;
  api.get.mockReset();
  api.post.mockReset();
  api.patch.mockReset();
  api.delete.mockReset();
  respuestas();
});

describe('OdooCalendario', () => {
  it('shows the week with timed events in their day and all-day events on top', async () => {
    await abrir();
    expect(screen.getByRole('heading', { name: '7 al 13 de diciembre de 2026' })).toBeInTheDocument();
    expect(pedidosEventos()).toEqual([{ desde: '2026-12-07T00:00:00-03:00', hasta: '2026-12-14T00:00:00-03:00' }]);
    expect(await within(columna('Miércoles 9 de diciembre')).findByRole('button', { name: /Visita Quiroga, 10:00 a 11:30/ })).toBeInTheDocument();
    expect(within(columna('Viernes 11 de diciembre, todo el día')).getByRole('button', { name: /Inventario, todo el día/ })).toBeInTheDocument();
  });

  it('moves between periods and views, asking each visible range', async () => {
    const user = await abrir();
    await user.click(screen.getByRole('button', { name: 'Siguiente' }));
    expect(await screen.findByRole('heading', { name: '14 al 20 de diciembre de 2026' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Mes' }));
    expect(await screen.findByRole('heading', { name: 'Diciembre de 2026' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mes' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('button', { name: 'Anterior' }));
    expect(await screen.findByRole('heading', { name: 'Noviembre de 2026' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Día' }));
    expect(await screen.findByRole('heading', { name: 'Domingo 1 de noviembre de 2026' })).toBeInTheDocument();
    await waitFor(() =>
      expect(pedidosEventos()).toEqual([
        { desde: '2026-12-07T00:00:00-03:00', hasta: '2026-12-14T00:00:00-03:00' },
        { desde: '2026-12-14T00:00:00-03:00', hasta: '2026-12-21T00:00:00-03:00' },
        { desde: '2026-11-30T00:00:00-03:00', hasta: '2027-01-04T00:00:00-03:00' },
        { desde: '2026-10-26T00:00:00-03:00', hasta: '2026-12-07T00:00:00-03:00' },
        { desde: '2026-11-01T00:00:00-03:00', hasta: '2026-11-02T00:00:00-03:00' },
      ]),
    );
  });

  it('the month shows each event in its day', async () => {
    await abrir('fecha=2026-12-09&vista=mes');
    expect(await within(columna('Miércoles 9 de diciembre')).findByRole('button', { name: /Visita Quiroga, 10:00/ })).toBeInTheDocument();
    expect(within(columna('Viernes 11 de diciembre')).getByRole('button', { name: /Inventario/ })).toBeInTheDocument();
  });

  it('creates an event with guests: exact body, then it shows', async () => {
    const creado = evento({ id: 3, nombre: 'Llamar a Quiroga', inicio: '2026-12-10T18:00:00Z', fin: '2026-12-10T19:00:00Z' });
    api.post.mockResolvedValueOnce({ status: 201, data: creado });
    const user = await abrir();
    await user.click(screen.getByRole('button', { name: 'Nuevo evento' }));
    const modal = await dialogo('Nuevo evento');
    await user.type(within(modal).getByLabelText('Nombre'), 'Llamar a Quiroga');
    await user.clear(within(modal).getByLabelText('Día'));
    await user.type(within(modal).getByLabelText('Día'), '2026-12-10');
    await user.clear(within(modal).getByLabelText('Desde'));
    await user.type(within(modal).getByLabelText('Desde'), '15:00');
    await user.clear(within(modal).getByLabelText('Hasta'));
    await user.type(within(modal).getByLabelText('Hasta'), '16:00');
    // invitees use the shared people picker: narrow by name, then tick
    const invitados = await within(modal).findByRole('group', { name: 'Invitados' });
    await user.type(within(invitados).getByPlaceholderText('Buscar persona...'), 'carla');
    expect(within(invitados).queryByRole('checkbox', { name: 'Ana Gómez' })).not.toBeInTheDocument();
    await user.click(within(invitados).getByRole('checkbox', { name: 'Carla Méndez' }));
    await user.type(within(modal).getByLabelText('Ubicación'), 'Oficina');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/odoo/calendario/eventos', {
        nombre: 'Llamar a Quiroga',
        inicio: '2026-12-10T15:00:00-03:00',
        fin: '2026-12-10T16:00:00-03:00',
        todo_el_dia: false,
        invitados: [7],
        ubicacion: 'Oficina',
        privado: false,
        invitados_editan: false,
      }),
    );
    expect(await within(columna('Jueves 10 de diciembre')).findByRole('button', { name: /Llamar a Quiroga/ })).toBeInTheDocument();
    sinDialogo();
  });

  it('an all-day event sends dates', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: evento({ id: 4, nombre: 'Feriado', inicio: '2026-12-08', fin: '2026-12-08', todo_el_dia: true }) });
    const user = await abrir();
    await user.click(screen.getByRole('button', { name: 'Nuevo evento' }));
    const modal = await dialogo('Nuevo evento');
    await user.type(within(modal).getByLabelText('Nombre'), 'Feriado');
    await user.click(within(modal).getByRole('checkbox', { name: 'Todo el día' }));
    await user.clear(within(modal).getByLabelText('Desde el día'));
    await user.type(within(modal).getByLabelText('Desde el día'), '2026-12-08');
    await user.clear(within(modal).getByLabelText('Hasta el día'));
    await user.type(within(modal).getByLabelText('Hasta el día'), '2026-12-08');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/odoo/calendario/eventos',
        expect.objectContaining({ nombre: 'Feriado', inicio: '2026-12-08', fin: '2026-12-08', todo_el_dia: true }),
      ),
    );
  });

  it('a create that Odoo refuses keeps the form open with the reason', async () => {
    api.post.mockRejectedValueOnce(falla(422, 'La fecha de fin no puede ser anterior a la de inicio.'));
    const user = await abrir();
    await user.click(screen.getByRole('button', { name: 'Nuevo evento' }));
    const modal = await dialogo('Nuevo evento');
    await user.type(within(modal).getByLabelText('Nombre'), 'Algo');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    expect(await within(modal).findByRole('alert')).toHaveTextContent('La fecha de fin no puede ser anterior a la de inicio.');
    expect(within(modal).getByLabelText('Nombre')).toHaveValue('Algo');
  });

  it('edits only what changed (guests outside Pricing are never dropped)', async () => {
    api.patch.mockResolvedValueOnce({ status: 200, data: { ...VISITA, nombre: 'Visita Quiroga (confirmada)' } });
    const user = await abrir();
    await user.click(await screen.findByRole('button', { name: /Visita Quiroga, 10:00/ }));
    const modal = await dialogo('Editar evento');
    expect(within(modal).getByLabelText('Ubicación')).toHaveValue('Av. Corrientes 1234');
    expect(within(modal).getByText('Martín Quiroga')).toBeInTheDocument();
    expect(within(modal).getByText('Sin responder')).toBeInTheDocument();
    await user.type(within(modal).getByLabelText('Nombre'), ' (confirmada)');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/odoo/calendario/eventos/1', { nombre: 'Visita Quiroga (confirmada)' }));
    expect(await screen.findByRole('button', { name: /Visita Quiroga \(confirmada\)/ })).toBeInTheDocument();
  });

  it("someone else's event opens read-only", async () => {
    const user = await abrir();
    await user.click(await screen.findByRole('button', { name: /Inventario, todo el día/ }));
    const modal = await dialogo('Evento');
    expect(within(modal).getByText('Organiza Carla Méndez. Solo quien lo organiza puede cambiarlo.')).toBeInTheDocument();
    expect(within(modal).getByLabelText('Nombre')).toHaveAttribute('readonly');
    expect(within(modal).queryByRole('button', { name: 'Guardar' })).not.toBeInTheDocument();
    expect(within(modal).queryByRole('button', { name: 'Eliminar' })).not.toBeInTheDocument();
  });

  describe('answering an invitation (signed-in user id 1)', () => {
    const MIA = { usuario_id: 1, nombre: null, estado: 'needsAction' };
    const respuesta = (modal) => within(modal).getByRole('group', { name: 'Tu respuesta' });

    it('an attendee sees his own answer and answers with his buttons; the modal stays open with the new answer', async () => {
      eventos = [VISITA, { ...INVENTARIO, invitados: [MIA] }];
      api.patch.mockResolvedValue({ data: { ...INVENTARIO, invitados: [{ ...MIA, estado: 'accepted' }] } });
      const user = await abrir();
      await user.click(await screen.findByRole('button', { name: /Inventario, todo el día/ }));
      const modal = await dialogo('Evento');
      expect(within(respuesta(modal)).getByText('Sin responder')).toBeInTheDocument();

      await user.click(within(respuesta(modal)).getByRole('button', { name: 'Voy' }));

      expect(api.patch).toHaveBeenCalledWith('/odoo/calendario/eventos/2/respuesta', { estado: 'accepted' });
      expect(await within(respuesta(modal)).findByText('Va')).toBeInTheDocument();
      expect(within(respuesta(modal)).getByRole('button', { name: 'Voy' })).toHaveAttribute('aria-pressed', 'true');
      expect(screen.getByRole('heading', { name: 'Evento' })).toBeInTheDocument();
    });

    it.each([
      ['No voy', 'declined'],
      ['Tal vez', 'tentative'],
    ])('%s sends %s', async (boton, estado) => {
      eventos = [{ ...INVENTARIO, invitados: [MIA] }];
      api.patch.mockResolvedValue({ data: { ...INVENTARIO, invitados: [{ ...MIA, estado }] } });
      const user = await abrir();
      await user.click(await screen.findByRole('button', { name: /Inventario, todo el día/ }));
      await user.click(within(respuesta(await dialogo('Evento'))).getByRole('button', { name: boton }));
      expect(api.patch).toHaveBeenCalledWith('/odoo/calendario/eventos/2/respuesta', { estado });
    });

    it('shows the API message when the answer fails and keeps the previous answer', async () => {
      eventos = [{ ...INVENTARIO, invitados: [{ ...MIA, estado: 'tentative' }] }];
      api.patch.mockRejectedValue(falla(404, 'No existe en Odoo o no lo podés ver.'));
      const user = await abrir();
      await user.click(await screen.findByRole('button', { name: /Inventario, todo el día/ }));
      const modal = await dialogo('Evento');
      await user.click(within(respuesta(modal)).getByRole('button', { name: 'No voy' }));
      expect(await within(modal).findByRole('alert')).toHaveTextContent('No existe en Odoo o no lo podés ver.');
      expect(within(respuesta(modal)).getByText('Tal vez', { selector: 'strong' })).toBeInTheDocument();
    });

    it('no answer buttons for the organizer or for someone not invited', async () => {
      eventos = [{ ...VISITA, invitados: [...VISITA.invitados, { ...MIA, estado: 'accepted' }] }, INVENTARIO];
      const user = await abrir();
      await user.click(await screen.findByRole('button', { name: /Visita Quiroga, 10:00/ }));
      expect(within(await dialogo('Editar evento')).queryByRole('group', { name: 'Tu respuesta' })).not.toBeInTheDocument();
      await user.click(within(await dialogo('Editar evento')).getByRole('button', { name: 'Cancelar' }));
      await user.click(await screen.findByRole('button', { name: /Inventario, todo el día/ }));
      expect(within(await dialogo('Evento')).queryByRole('group', { name: 'Tu respuesta' })).not.toBeInTheDocument();
    });
  });

  it('an attendee the organizer lets edit does not get Eliminar (only the organizer deletes)', async () => {
    eventos = [{ ...VISITA, organizador: { usuario_id: 7, nombre: 'Carla Méndez' }, puede_borrar: false }];
    const user = await abrir();
    await user.click(await screen.findByRole('button', { name: /Visita Quiroga, 10:00/ }));
    const modal = await dialogo('Editar evento');
    expect(within(modal).getByRole('button', { name: 'Guardar' })).toBeInTheDocument();
    expect(within(modal).queryByRole('button', { name: 'Eliminar' })).not.toBeInTheDocument();
  });

  it('shows both a read error and an event that could not be opened', async () => {
    api.get.mockImplementation((url) => {
      if (url === PERSONAS_URL) return Promise.resolve({ data: PERSONAS });
      if (url === '/odoo/calendario/eventos') return Promise.reject(falla(503, 'Odoo no responde.'));
      return Promise.reject(falla(404, 'No existe.'));
    });
    await abrir('fecha=2026-12-09&vista=semana&evento=99');
    const alerta = await screen.findByRole('alert');
    await waitFor(() => expect(alerta).toHaveTextContent('Odoo no responde.'));
    await waitFor(() => expect(alerta).toHaveTextContent('No se pudo abrir el evento: No existe.'));
  });

  it('the organizer chooses whether the attendees may edit: on when creating, changed alone when editing', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: evento({ id: 5, nombre: 'Revisión', inicio: '2026-12-10T18:00:00Z', fin: '2026-12-10T19:00:00Z' }) });
    api.patch.mockResolvedValueOnce({ status: 200, data: { ...VISITA, invitados_editan: true } });
    const user = await abrir();
    await user.click(screen.getByRole('button', { name: 'Nuevo evento' }));
    let modal = await dialogo('Nuevo evento');
    await user.type(within(modal).getByLabelText('Nombre'), 'Revisión');
    const nuevo = within(modal).getByRole('switch', { name: 'Los invitados pueden editar' });
    expect(nuevo).not.toBeChecked();
    await user.click(nuevo);
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(api.post.mock.calls[0][1].invitados_editan).toBe(true));
    sinDialogo();

    await user.click(await screen.findByRole('button', { name: /Visita Quiroga, 10:00/ }));
    modal = await dialogo('Editar evento');
    await user.click(within(modal).getByRole('switch', { name: 'Los invitados pueden editar' }));
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/odoo/calendario/eventos/1', { invitados_editan: true }));
  });

  it('an attendee the organizer lets edit can change the event, but neither delete it nor see the switch', async () => {
    eventos = [evento({ ...INVENTARIO, invitados_editan: true, puede_editar: true, puede_borrar: false })];
    api.patch.mockResolvedValueOnce({ status: 200, data: { ...eventos[0], nombre: 'Inventario anual' } });
    const user = await abrir();
    await user.click(await screen.findByRole('button', { name: /Inventario, todo el día/ }));
    const modal = await dialogo('Editar evento');
    expect(within(modal).queryByRole('switch', { name: 'Los invitados pueden editar' })).not.toBeInTheDocument();
    expect(within(modal).queryByRole('button', { name: 'Eliminar' })).not.toBeInTheDocument();
    await user.type(within(modal).getByLabelText('Nombre'), ' anual');
    await user.click(within(modal).getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/odoo/calendario/eventos/2', { nombre: 'Inventario anual' }));
  });

  it('Pricing people come without a name and the screen fills it in (organizer, attendees, tooltip)', async () => {
    // The signed-in user of the global authStore mock (src/test/setup.js) is { id: 1, nombre: 'Test User' }.
    eventos = [
      evento({
        id: 3,
        nombre: 'Reunión',
        inicio: '2026-12-10T13:00:00Z',
        fin: '2026-12-10T14:00:00Z',
        organizador: { usuario_id: 7, nombre: null },
        invitados: [
          { usuario_id: 7, nombre: null, estado: 'accepted' },
          { usuario_id: 1, nombre: null, estado: 'needsAction' },
          { usuario_id: null, nombre: 'Martín Quiroga', estado: 'needsAction' },
        ],
        puede_editar: false,
        puede_borrar: false,
      }),
    ];
    const user = await abrir();
    const boton = await screen.findByRole('button', { name: /Reunión, 10:00/ });
    expect(boton).toHaveAttribute('title', expect.stringContaining('· Carla Méndez'));
    await user.click(boton);
    const modal = await dialogo('Evento');
    expect(within(modal).getByText('Organiza Carla Méndez. Solo quien lo organiza puede cambiarlo.')).toBeInTheDocument();
    for (const nombre of ['Carla Méndez', 'Test User', 'Martín Quiroga']) {
      expect(within(modal).getByText(nombre)).toBeInTheDocument();
    }
  });

  it('deletes after confirming', async () => {
    api.delete.mockResolvedValueOnce({ status: 204 });
    const user = await abrir();
    await user.click(await screen.findByRole('button', { name: /Visita Quiroga, 10:00/ }));
    const modal = await dialogo('Editar evento');
    await user.click(within(modal).getByRole('button', { name: 'Eliminar' }));
    expect(api.delete).not.toHaveBeenCalled();
    await user.click(within(modal).getByRole('button', { name: 'Sí, eliminar' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/odoo/calendario/eventos/1'));
    await waitFor(() => expect(screen.queryByRole('button', { name: /Visita Quiroga/ })).not.toBeInTheDocument());
  });

  it('a drop on a slot moves the event there, sending only start and end', async () => {
    api.patch.mockResolvedValueOnce({ status: 200, data: { ...VISITA, inicio: '2026-12-11T18:00:00Z', fin: '2026-12-11T19:30:00Z' } });
    await abrir();
    await screen.findByRole('button', { name: /Visita Quiroga, 10:00/ });
    await act(async () => dnd.onDragEnd({ active: { id: 'evento-1' }, over: { id: 'slot-2026-12-11-900' } }));
    expect(api.patch).toHaveBeenCalledWith('/odoo/calendario/eventos/1', {
      inicio: '2026-12-11T15:00:00-03:00',
      fin: '2026-12-11T16:30:00-03:00',
    });
    expect(await within(columna('Viernes 11 de diciembre')).findByRole('button', { name: /Visita Quiroga, 15:00 a 16:30/ })).toBeInTheDocument();
  });

  it('a move Odoo refuses puts the event back and says why', async () => {
    api.patch.mockRejectedValueOnce(falla(403, 'No tenés permiso en Odoo para eso.'));
    await abrir();
    await screen.findByRole('button', { name: /Visita Quiroga, 10:00/ });
    await act(async () => dnd.onDragEnd({ active: { id: 'evento-1' }, over: { id: 'slot-2026-12-11-900' } }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No se movió: No tenés permiso en Odoo para eso.');
    expect(within(columna('Miércoles 9 de diciembre')).getByRole('button', { name: /Visita Quiroga, 10:00 a 11:30/ })).toBeInTheDocument();
  });

  it('a drop on the same place or outside the calendar sends nothing', async () => {
    await abrir();
    await screen.findByRole('button', { name: /Visita Quiroga, 10:00/ });
    await act(async () => dnd.onDragEnd({ active: { id: 'evento-1' }, over: null }));
    await act(async () => dnd.onDragEnd({ active: { id: 'evento-1' }, over: { id: 'slot-2026-12-09-600' } }));
    expect(api.patch).not.toHaveBeenCalled();
  });

  it('team view (odoo.ver_equipo): picking people asks their events too', async () => {
    perms.granted = ['odoo.calendario_tareas', 'odoo.ver_equipo'];
    const user = await abrir();
    await user.click(screen.getByRole('button', { name: /Equipo/ }));
    // the shared people picker: narrow by name, then tick
    const equipo = await screen.findByRole('group', { name: 'Ver el calendario de' });
    await user.type(within(equipo).getByPlaceholderText('Buscar persona...'), 'méndez');
    expect(within(equipo).queryByRole('checkbox', { name: 'Ana Gómez' })).not.toBeInTheDocument();
    await user.click(within(equipo).getByRole('checkbox', { name: 'Carla Méndez' }));
    await waitFor(() => expect(pedidosEventos().at(-1)).toEqual({ desde: '2026-12-07T00:00:00-03:00', hasta: '2026-12-14T00:00:00-03:00', usuarios: '7' }));
    expect(screen.getByRole('button', { name: /Equipo \(1\)/ })).toBeInTheDocument();
    await user.click(within(equipo).getByRole('button', { name: 'Limpiar (1)' }));
    await waitFor(() => expect(pedidosEventos().at(-1).usuarios).toBeUndefined());
  });

  it('without odoo.ver_equipo there is no team view', async () => {
    await abrir();
    expect(screen.queryByRole('button', { name: /Equipo/ })).not.toBeInTheDocument();
    expect(pedidosEventos().every((p) => p.usuarios === undefined)).toBe(true);
  });

  it('?evento= (bell link) opens that event on its day and drops the parameter', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/odoo/calendario/eventos/1') return Promise.resolve({ data: VISITA });
      if (url === '/odoo/calendario/eventos') return Promise.resolve({ data: eventos });
      if (url === PERSONAS_URL) return Promise.resolve({ data: PERSONAS });
      return Promise.reject(new Error(url));
    });
    await abrir('fecha=2026-11-02&vista=mes&evento=1');
    const modal = await dialogo('Editar evento');
    expect(within(modal).getByLabelText('Nombre')).toHaveValue('Visita Quiroga');
    expect(await screen.findByRole('heading', { name: 'Diciembre de 2026' })).toBeInTheDocument();
    await waitFor(() =>
      expect(pedidosEventos().at(-1)).toEqual({ desde: '2026-11-30T00:00:00-03:00', hasta: '2027-01-04T00:00:00-03:00' }),
    );
    expect(screen.getByRole('status', { name: 'Ruta' })).not.toHaveTextContent('evento=');
  });

  it('?evento= of an event that is gone says so and stays on the calendar', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/odoo/calendario/eventos/9') return Promise.reject(falla(404, 'El evento no existe o no lo podés ver.'));
      if (url === '/odoo/calendario/eventos') return Promise.resolve({ data: eventos });
      if (url === PERSONAS_URL) return Promise.resolve({ data: PERSONAS });
      return Promise.reject(new Error(url));
    });
    await abrir('fecha=2026-12-09&vista=semana&evento=9');
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo abrir el evento: El evento no existe o no lo podés ver.');
    sinDialogo();
    expect(screen.getByRole('heading', { name: '7 al 13 de diciembre de 2026' })).toBeInTheDocument();
  });

  it('asks the people from the route the backend router really serves', async () => {
    const fuente = fs.readFileSync(ROUTER, 'utf8');
    const prefijo = fuente.match(/APIRouter\(prefix="([^"]+)"/)[1];
    expect(fuente).toMatch(/@router\.get\("\/personas"/);
    expect(`${prefijo}/personas`).toBe(PERSONAS_URL);
    await abrir();
    expect(api.get).toHaveBeenCalledWith(PERSONAS_URL);
  });

  it('says so when the people cannot be read, instead of an empty picker', async () => {
    perms.granted = ['odoo.calendario_tareas', 'odoo.ver_equipo'];
    api.get.mockImplementation((url) => {
      if (url === '/odoo/calendario/eventos') return Promise.resolve({ data: eventos });
      if (url === '/odoo/calendario/cumpleanos') return Promise.resolve({ data: [] });
      return Promise.reject(falla(503, 'Odoo no responde.'));
    });
    const user = await abrir();
    await user.click(screen.getByRole('button', { name: /Equipo/ }));
    expect(await screen.findByText('No se pudo cargar la lista de personas: Odoo no responde.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Nuevo evento' }));
    const modal = await dialogo('Nuevo evento');
    expect(within(modal).getByText('No se pudo cargar la lista de personas: Odoo no responde.')).toBeInTheDocument();
    expect(screen.queryByText('No hay otras personas con Odoo.')).not.toBeInTheDocument();
  });

  it('says why when the events cannot be read', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/odoo/calendario/eventos') return Promise.reject(falla(503, 'Odoo no responde, probá en un rato.'));
      return Promise.resolve({ data: url === '/odoo/calendario/cumpleanos' ? [] : PERSONAS });
    });
    await abrir();
    expect(await screen.findByRole('alert')).toHaveTextContent('Odoo no responde, probá en un rato.');
  });
  describe('birthdays (L-cumple)', () => {
    const chip = () => screen.queryByRole('button', { name: /Cumpleaños: Laura Demo, todo el día/ });

    it('shows them next to my events, asking the same range', async () => {
      cumples = [CUMPLE];
      await abrir();
      expect(await within(columna('Jueves 10 de diciembre, todo el día')).findByRole('button', { name: /Cumpleaños: Laura Demo, todo el día/ })).toBeInTheDocument();
      expect(pedidosCumples()).toEqual([{ desde: '2026-12-07T00:00:00-03:00', hasta: '2026-12-14T00:00:00-03:00' }]);
      expect(screen.getByRole('button', { name: /Inventario, todo el día/ })).toBeInTheDocument();
    });

    it('the Cumpleaños filter hides them, stops asking and is remembered', async () => {
      cumples = [CUMPLE];
      const user = await abrir();
      await waitFor(() => expect(chip()).toBeInTheDocument());
      await user.click(screen.getByRole('checkbox', { name: 'Cumpleaños' }));
      expect(chip()).not.toBeInTheDocument();
      expect(localStorage.getItem('calendario.cumpleanos')).toBe('0');
      await user.click(screen.getByRole('button', { name: 'Siguiente' }));
      await waitFor(() => expect(pedidosEventos()).toHaveLength(2));
      expect(pedidosCumples()).toHaveLength(1);
    });

    it('starts hidden when this browser hid them', async () => {
      cumples = [CUMPLE];
      localStorage.setItem('calendario.cumpleanos', '0');
      await abrir();
      expect(screen.getByRole('checkbox', { name: 'Cumpleaños' })).not.toBeChecked();
      expect(pedidosCumples()).toEqual([]);
    });

    it('a birthday opens read-only, saying it comes from the employee file', async () => {
      cumples = [CUMPLE];
      const user = await abrir();
      await waitFor(() => expect(chip()).toBeInTheDocument());
      await user.click(chip());
      const modal = await dialogo('Evento');
      expect(within(modal).getByText('Cumpleaños del legajo. Se cambia desde el legajo en RRHH.')).toBeInTheDocument();
      expect(within(modal).getByLabelText('Nombre')).toHaveAttribute('readonly');
      expect(within(modal).queryByRole('button', { name: 'Eliminar' })).not.toBeInTheDocument();
    });

    it('without Odoo access the calendar shows only the birthdays', async () => {
      perms.granted = [];
      cumples = [CUMPLE];
      await abrir(undefined, pedidosCumples);
      await waitFor(() => expect(chip()).toBeInTheDocument());
      expect(pedidosEventos()).toEqual([]);
      expect(api.get).not.toHaveBeenCalledWith(PERSONAS_URL);
      expect(screen.queryByRole('button', { name: /Nuevo evento/ })).not.toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('if the birthdays cannot be read my events still show, with a note', async () => {
      api.get.mockImplementation((url) => {
        if (url === '/odoo/calendario/cumpleanos') return Promise.reject(falla(503, 'Los cumpleaños todavía no están disponibles; avisale a sistemas.'));
        if (url === '/odoo/calendario/eventos') return Promise.resolve({ data: eventos });
        return Promise.resolve({ data: PERSONAS });
      });
      await abrir();
      expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron leer los cumpleaños: Los cumpleaños todavía no están disponibles; avisale a sistemas.');
      expect(await screen.findByRole('button', { name: /Inventario, todo el día/ })).toBeInTheDocument();
    });
  });
});

// "Pegar o arrastrar invitación": a Google Calendar / Meet invite, pasted or dropped as invite.ics, opens the
// "Nuevo evento" form already filled; nothing is saved until "Guardar". Today is fixed so the yearless date is known.
describe('OdooCalendario: pegar o arrastrar invitación', () => {
  const INVITACION = [
    'Meet Gauss - MG',
    'Lunes, 21 de diciembre · 15:00 – 16:00',
    'Zona horaria: Hora estándar de Argentina - Córdoba',
    'Información para unirse con Google Meet',
    'Enlace de la videollamada: https://meet.google.com/tcy-aemy-pii',
  ].join('\n');
  const zona = (modal) => within(modal).getByRole('region', { name: 'Soltá acá la invitación' });

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-21T12:00:00-03:00'));
  });
  afterEach(() => vi.useRealTimers());

  async function abrirInvitacion() {
    const user = await abrir('fecha=2026-12-21&vista=semana');
    await user.click(screen.getByRole('button', { name: 'Pegar o arrastrar invitación' }));
    return { user, modal: await dialogo('Pegar o arrastrar invitación') };
  }

  it('a pasted invite opens the filled form and one click saves it as the person', async () => {
    api.post.mockResolvedValueOnce({
      status: 201,
      data: evento({ id: 8, nombre: 'Meet Gauss - MG', inicio: '2026-12-21T18:00:00Z', fin: '2026-12-21T19:00:00Z' }),
    });
    const { user, modal } = await abrirInvitacion();
    await user.click(within(modal).getByLabelText('Texto de la invitación'));
    await user.paste(INVITACION);
    const form = await dialogo('Nuevo evento');
    expect(screen.queryByRole('heading', { name: 'Pegar o arrastrar invitación' })).not.toBeInTheDocument();
    expect(within(form).getByText('Revisá los datos leídos de la invitación y tocá Guardar.')).toBeInTheDocument();
    expect(within(form).getByLabelText('Nombre')).toHaveValue('Meet Gauss - MG');
    expect(within(form).getByLabelText('Día')).toHaveValue('2026-12-21');
    expect(within(form).getByLabelText('Desde')).toHaveValue('15:00');
    expect(within(form).getByLabelText('Hasta')).toHaveValue('16:00');
    expect(within(form).getByLabelText('Ubicación')).toHaveValue('https://meet.google.com/tcy-aemy-pii');
    expect(api.post).not.toHaveBeenCalled();
    await user.click(within(form).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/odoo/calendario/eventos', {
        nombre: 'Meet Gauss - MG',
        inicio: '2026-12-21T15:00:00-03:00',
        fin: '2026-12-21T16:00:00-03:00',
        todo_el_dia: false,
        invitados: [],
        ubicacion: 'https://meet.google.com/tcy-aemy-pii',
        descripcion: 'Información para unirse con Google Meet\nEnlace de la videollamada: https://meet.google.com/tcy-aemy-pii',
        privado: false,
        invitados_editan: false,
      }),
    );
  });

  it('the filled form stays editable before saving', async () => {
    api.post.mockResolvedValueOnce({ status: 201, data: evento({ id: 9, nombre: 'Gauss', inicio: '2026-12-21T19:00:00Z', fin: '2026-12-21T20:00:00Z' }) });
    const { user, modal } = await abrirInvitacion();
    await user.type(within(modal).getByLabelText('Texto de la invitación'), 'Meet Gauss - MG{enter}Lunes, 21 de diciembre · 15:00 – 16:00');
    await user.click(within(modal).getByRole('button', { name: 'Leer invitación' }));
    const form = await dialogo('Nuevo evento');
    await user.clear(within(form).getByLabelText('Desde'));
    await user.type(within(form).getByLabelText('Desde'), '16:00');
    await user.clear(within(form).getByLabelText('Hasta'));
    await user.type(within(form).getByLabelText('Hasta'), '17:00');
    await user.click(within(form).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/odoo/calendario/eventos',
        expect.objectContaining({ nombre: 'Meet Gauss - MG', inicio: '2026-12-21T16:00:00-03:00', fin: '2026-12-21T17:00:00-03:00' }),
      ),
    );
  });

  it('text it cannot read shows what is missing and saves nothing', async () => {
    const { user, modal } = await abrirInvitacion();
    await user.click(within(modal).getByLabelText('Texto de la invitación'));
    await user.paste('Hola, ¿nos juntamos la semana que viene?');
    expect(await within(modal).findByRole('alert')).toHaveTextContent(
      'No se pudo leer la invitación: falta la fecha (por ejemplo «Lunes, 21 de diciembre · 15:00 – 16:00»).',
    );
    expect(screen.queryByRole('heading', { name: 'Nuevo evento' })).not.toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('a dropped invite.ics opens the filled form', async () => {
    const ics = [
      'BEGIN:VCALENDAR',
      'BEGIN:VEVENT',
      'DTSTART;TZID=America/Argentina/Cordoba:20261222T100000',
      'DTEND;TZID=America/Argentina/Cordoba:20261222T110000',
      'SUMMARY:Revisión con Gauss',
      'X-GOOGLE-CONFERENCE:https://meet.google.com/abc-defg-hij',
      'END:VEVENT',
      'END:VCALENDAR',
    ].join('\r\n');
    const { modal } = await abrirInvitacion();
    const archivo = new File([ics], 'invite.ics', { type: 'text/calendar' });
    fireEvent.drop(zona(modal), { dataTransfer: { files: [archivo], types: ['Files'], getData: () => '' } });
    const form = await dialogo('Nuevo evento');
    expect(within(form).getByLabelText('Nombre')).toHaveValue('Revisión con Gauss');
    expect(within(form).getByLabelText('Día')).toHaveValue('2026-12-22');
    expect(within(form).getByLabelText('Desde')).toHaveValue('10:00');
    expect(within(form).getByLabelText('Hasta')).toHaveValue('11:00');
    expect(within(form).getByLabelText('Ubicación')).toHaveValue('https://meet.google.com/abc-defg-hij');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('a dropped file that is not .ics is refused by name', async () => {
    const { modal } = await abrirInvitacion();
    const pdf = new File(['%PDF'], 'invitacion.pdf', { type: 'application/pdf' });
    fireEvent.drop(zona(modal), { dataTransfer: { files: [pdf], types: ['Files'], getData: () => '' } });
    expect(await within(modal).findByRole('alert')).toHaveTextContent(
      'Solo se aceptan archivos .ics (la invitación de Google Calendar): «invitacion.pdf» no lo es.',
    );
    expect(screen.queryByRole('heading', { name: 'Nuevo evento' })).not.toBeInTheDocument();
  });

  it('only people who can create events see the button', async () => {
    perms.granted = [];
    render(
      <MemoryRouter initialEntries={['/calendario?fecha=2026-12-21&vista=semana']}>
        <OdooCalendario />
      </MemoryRouter>,
    );
    await waitFor(() => expect(pedidosCumples().length).toBeGreaterThan(0));
    expect(screen.queryByRole('button', { name: 'Pegar o arrastrar invitación' })).not.toBeInTheDocument();
  });
});
