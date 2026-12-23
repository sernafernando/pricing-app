/**
 * Inicio → Mis pendientes: the user's WhatsApp chats waiting an answer, Odoo tasks overdue or due today and today's
 * Actividad diaria not loaded yet, each a count and a link. A part is shown only with its permission, when its screen
 * is in this build and when its API answers: a missing API (not deployed yet) or a refusal hides it without an error.
 * Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import Inicio from './Inicio';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));
const sse = vi.hoisted(() => ({ handlers: {} }));
vi.mock('../hooks/useSSEChannel', () => ({
  useSSEChannel: (channel, handler, { enabled = true, onOpen } = {}) => {
    if (enabled) sse.handlers[channel] = handler;
    if (enabled) sse.alAbrir = onOpen;
  },
}));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));
// The catalog the page reads decides whether a part's screen exists: the tests set it to exactly the parts' screens
// (the real catalog minus /tareas and /crm/actividad, plus `extra`), whether or not this build already has them.
const pantallas = vi.hoisted(() => ({ extra: [] }));
vi.mock('../registry/screenCatalog', async (importOriginal) => {
  const real = await importOriginal();
  return {
    ...real,
    get SCREENS() {
      const propias = new Set(['/tareas', '/crm/actividad']);
      return [...real.SCREENS.filter((p) => !propias.has(p.path)), ...pantallas.extra];
    },
  };
});

const TAREAS = { path: '/tareas', label: 'Tareas', section: 'Operaciones', permisos: ['odoo.calendario_tareas'], scope: 'permiso' };
const ACTIVIDAD = { path: '/crm/actividad', label: 'Actividad diaria', section: 'Gestión', permisos: ['crm.cargar_actividad'], scope: 'permiso' };
const falla = (status) => Object.assign(new Error(String(status)), { response: { status, data: {} } });
const CONTEOS = { todos: 40, mios: 12, sin_responder: 3, por_vincular: 5, internos: 1 };
const tarea = (id, vence, vencida = false) => ({ id, nombre: `Tarea ${id}`, vence, vencida });

let respuestas;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-10T14:00:00Z')); // 11:00 in Buenos Aires
  perms.granted = ['whatsapp.ver', 'odoo.calendario_tareas', 'crm.cargar_actividad'];
  pantallas.extra = [TAREAS, ACTIVIDAD];
  respuestas = {
    '/whatsapp/chats': () => Promise.resolve({ data: { items: [], total: 40, conteos: CONTEOS, lineas: [] } }),
    '/odoo/tareas/mias': () =>
      Promise.resolve({
        data: [
          tarea(1, '2026-12-08T15:00:00Z', true),
          tarea(2, '2026-12-09T15:00:00Z', true),
          tarea(3, '2026-12-10T20:00:00Z'),
          tarea(4, '2026-12-11T02:00:00Z'), // 23:00 on the 10th in Buenos Aires: due today
          tarea(5, '2026-12-12T15:00:00Z'),
          tarea(6, null),
        ],
      }),
    '/crm/actividad/2026-12-10': () => Promise.resolve({ data: { fecha: '2026-12-10', estado: 'sin_cargar' } }),
  };
  api.get.mockReset();
  api.get.mockImplementation((url) => (respuestas[url] ? respuestas[url]() : Promise.reject(falla(404))));
});
afterEach(() => vi.useRealTimers());

const pagina = () =>
  render(
    <MemoryRouter>
      <Inicio />
    </MemoryRouter>,
  );
const parte = (nombre) => screen.findByRole('region', { name: nombre });

describe('Inicio — Mis pendientes', () => {
  it('shows each part as a count and a link', async () => {
    pagina();
    const whatsapp = await parte('WhatsApp');
    expect(within(whatsapp).getByRole('link', { name: /^3 chats sin responder/ })).toHaveAttribute('href', '/whatsapp?filtro=sin_responder');
    expect(api.get).toHaveBeenCalledWith('/whatsapp/chats', { params: { limit: 1 } });

    const tareas = await parte('Tareas de Odoo');
    expect(within(tareas).getByRole('link', { name: /2 vencidas/ })).toHaveAttribute('href', '/tareas');
    expect(within(tareas).getByRole('link', { name: /2 para hoy/ })).toHaveAttribute('href', '/tareas');

    const actividad = await parte('Actividad diaria');
    expect(within(actividad).getByRole('link', { name: /Hoy sin cargar/ })).toHaveAttribute('href', '/crm/actividad');
  });

  it('a part with nothing pending says so', async () => {
    respuestas['/whatsapp/chats'] = () => Promise.resolve({ data: { items: [], total: 0, conteos: { ...CONTEOS, sin_responder: 0 }, lineas: [] } });
    respuestas['/odoo/tareas/mias'] = () => Promise.resolve({ data: [tarea(5, '2026-12-12T15:00:00Z')] });
    respuestas['/crm/actividad/2026-12-10'] = () => Promise.resolve({ data: { fecha: '2026-12-10', estado: 'cargado', contactos_efectivos: 4 } });
    pagina();
    expect(within(await parte('WhatsApp')).getByText('Ningún chat sin responder')).toBeInTheDocument();
    expect(within(await parte('Tareas de Odoo')).getByText('Nada vencido ni para hoy')).toBeInTheDocument();
    expect(within(await parte('Actividad diaria')).getByText('Hoy ya está cargada')).toBeInTheDocument();
  });

  // The inbox counts every chat the user reads (all lines with ver_todas_lineas), not only his own: the label says so.
  it('says the WhatsApp count covers the lines the user reads', async () => {
    pagina();
    const whatsapp = await parte('WhatsApp');
    expect(within(whatsapp).getByRole('link', { name: '3 chats sin responder en las líneas que leés' })).toBeInTheDocument();
    expect(whatsapp).not.toHaveTextContent(/tuyos/);
  });

  // Actividad diaria is loaded Monday to Friday: on a Buenos Aires weekend the part is not shown nor asked.
  it.each([
    ['Saturday', '2026-12-12T14:00:00Z'],
    ['Sunday', '2026-12-14T02:30:00Z'], // 23:30 on Sunday the 13th in Buenos Aires
  ])('on %s the daily activity is not asked', async (_dia, instante) => {
    vi.setSystemTime(new Date(instante));
    pagina();
    await parte('WhatsApp');
    await parte('Tareas de Odoo');
    expect(screen.queryByRole('region', { name: 'Actividad diaria' })).not.toBeInTheDocument();
    expect(api.get.mock.calls.map(([url]) => url).filter((url) => url.startsWith('/crm/'))).toEqual([]);
  });

  it('hides a part without its permission and never asks its API', async () => {
    perms.granted = ['whatsapp.ver'];
    pagina();
    await parte('WhatsApp');
    expect(screen.queryByRole('region', { name: 'Tareas de Odoo' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Actividad diaria' })).not.toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('hides a part whose screen is not in this build, without asking its API', async () => {
    pantallas.extra = [];
    pagina();
    await parte('WhatsApp');
    expect(screen.queryByRole('region', { name: 'Tareas de Odoo' })).not.toBeInTheDocument();
    expect(api.get).not.toHaveBeenCalledWith('/odoo/tareas/mias');
    expect(api.get).not.toHaveBeenCalledWith('/crm/actividad/2026-12-10');
  });

  it('hides a part whose API is not deployed or refuses, with no error shown', async () => {
    respuestas['/odoo/tareas/mias'] = () => Promise.reject(falla(404));
    respuestas['/crm/actividad/2026-12-10'] = () => Promise.reject(falla(403));
    pagina();
    await parte('WhatsApp');
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledTimes(3));
    await Promise.resolve();
    expect(screen.queryByRole('region', { name: 'Tareas de Odoo' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Actividad diaria' })).not.toBeInTheDocument();
    expect(screen.queryByText(/No se pudo/)).not.toBeInTheDocument();
  });

  it('a server failure says the part could not be read', async () => {
    respuestas['/odoo/tareas/mias'] = () => Promise.reject(falla(502));
    pagina();
    expect(within(await parte('Tareas de Odoo')).getByText('No se pudo leer. Probá de nuevo en un rato.')).toBeInTheDocument();
  });

  it('with no part to show, says there is nothing to follow here', async () => {
    perms.granted = [];
    pagina();
    expect(await screen.findByText(/No hay pendientes para mostrarte/)).toBeInTheDocument();
    expect(api.get).not.toHaveBeenCalled();
  });

  it('lists my unread mail: a count to the Mail inbox and each mail to itself', async () => {
    // Owner 15/12: "mis pendientes debería traer los mails sin leer que tenés".
    perms.granted = ['mail.ver'];
    respuestas['/mail/mensajes'] = () =>
      Promise.resolve({
        data: {
          total: 7,
          no_leidos: 7,
          mensajes: [
            { id: 31, entrante: true, de: 'cliente@example.org', de_nombre: 'Cliente Ejemplo', asunto: 'Pedido de precios', leido: false },
            { id: 30, entrante: true, de: 'otro@example.org', de_nombre: null, asunto: null, leido: false },
          ],
        },
      });
    pagina();
    const mail = await parte('Mail');
    expect(api.get).toHaveBeenCalledWith('/mail/mensajes', { params: { carpeta: 'recibidos', no_leidos: true, limit: 5 } });
    expect(within(mail).getByRole('link', { name: /^7 mails sin leer/ })).toHaveAttribute('href', '/mail?filtro=no_leidos');
    expect(within(mail).getByRole('link', { name: /Cliente Ejemplo.*Pedido de precios/ })).toHaveAttribute('href', '/mail?mensaje=31');
    expect(within(mail).getByRole('link', { name: /otro@example.org.*\(sin asunto\)/ })).toHaveAttribute('href', '/mail?mensaje=30');
  });

  it('the Mail count follows the live channel and a tab that comes back, and a failure keeps it', async () => {
    perms.granted = ['mail.ver'];
    let n = 7;
    respuestas['/mail/mensajes'] = () => Promise.resolve({ data: { total: n, no_leidos: n, mensajes: [] } });
    pagina();
    const mail = await parte('Mail');
    n = 6;
    act(() => sse.handlers['mail:nuevo']({ channel: 'mail:nuevo', data: { hint: 'leido', ids: [31] } }));
    expect(await within(mail).findByRole('link', { name: /^6 mails sin leer/ })).toBeInTheDocument();
    n = 5;
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    expect(await within(mail).findByRole('link', { name: /^5 mails sin leer/ })).toBeInTheDocument();
    n = 4;
    act(() => sse.alAbrir()); // the stream reopened: what came meanwhile was lost
    expect(await within(mail).findByRole('link', { name: /^4 mails sin leer/ })).toBeInTheDocument();
    respuestas['/mail/mensajes'] = () => Promise.reject(falla(500));
    await act(async () => sse.handlers['mail:nuevo']({ channel: 'mail:nuevo', data: { hint: 'reload' } }));
    await new Promise((r) => setTimeout(r, 200));
    expect(within(mail).getByRole('link', { name: /^4 mails sin leer/ })).toBeInTheDocument();
    respuestas['/mail/mensajes'] = () => Promise.reject(falla(403)); // the permission is gone: so is the part
    act(() => sse.handlers['mail:nuevo']({ channel: 'mail:nuevo', data: { hint: 'reload' } }));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Mail' })).not.toBeInTheDocument());
  });

  it('several Mail events in a row are one request', async () => {
    perms.granted = ['mail.ver'];
    respuestas['/mail/mensajes'] = () => Promise.resolve({ data: { total: 1, no_leidos: 1, mensajes: [] } });
    pagina();
    await parte('Mail');
    api.get.mockClear();
    act(() => [1, 2, 3].forEach((id) => sse.handlers['mail:nuevo']({ channel: 'mail:nuevo', data: { hint: 'leido', ids: [id] } })));
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 200));
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('with no unread mail the Mail part says so', async () => {
    perms.granted = ['mail.ver'];
    respuestas['/mail/mensajes'] = () => Promise.resolve({ data: { total: 0, no_leidos: 0, mensajes: [] } });
    pagina();
    expect(within(await parte('Mail')).getByText('Ningún mail sin leer')).toBeInTheDocument();
  });
});
