/**
 * CRM → Mi día (D4a PR 3, plan crm-d4-plan.md §9 + L5, contract of feat/crm-actividad-llamadas @75176b0c2): the
 * seller's calls and WhatsApp conversations of the day, classified from the keyboard, unanswered chats first, the day
 * counters with the median response time, and the manual block. Mocked API; invented numbers and contacts.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import CrmMiDia from './CrmMiDia';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));
let permisos;
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => permisos.includes(p) }) }));
const YO = 3;
vi.mock('../store/authStore', () => ({ useAuthStore: (elegir) => elegir({ user: { id: YO } }) }));
const VENDEDORES = [
  { usuario_id: 5, nombre: 'Vendedora Inventada' },
  { usuario_id: 6, nombre: 'Vendedor Ficticio' },
];

const llamada = (extra) => ({
  origen: 'llamada',
  id: 10,
  hora: '2026-12-10T12:05:00Z',
  contacto: '54911000000 01',
  direccion: 'IN',
  atendida: true,
  clasificable: true,
  pendiente: true,
  tipo: null,
  ...extra,
});
const chat = (extra) => ({
  origen: 'whatsapp',
  id: 77,
  hora: '2026-12-10T13:00:00Z',
  contacto: 'Ferretería Ficticia',
  atendida: true,
  clasificable: true,
  pendiente: true,
  tipo: null,
  requiere_respuesta: true,
  respondida: true,
  minutos_respuesta: 12,
  ...extra,
});
const sinResponder = chat({ id: 88, contacto: 'Cliente Inventado', atendida: false, clasificable: false, respondida: false, minutos_respuesta: null });

const DIA = {
  fecha: '2026-12-10',
  estado: 'sin_cargar',
  llamadas: 3,
  conversaciones: 2,
  contactos_efectivos: 1,
  cotizaciones: 0,
  prospectos_nuevos: 0,
  seguimientos: 0,
  incidentes: 0,
  sin_clasificar: 4,
  requerian_respuesta: 2,
  respondidas: 1,
  sin_responder: 1,
  mediana_respuesta_whatsapp_min: 12.5,
  mediana_respuesta_mail_min: null,
};

let items;
afterEach(() => vi.useRealTimers());
beforeEach(() => {
  vi.clearAllMocks();
  permisos = ['crm.cargar_actividad'];
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-10T15:00:00Z')); // noon in Buenos Aires: the page opens on 2026-12-10
  items = [llamada(), llamada({ id: 11, contacto: '54911000000 02', direccion: 'OUT', atendida: false, clasificable: false, pendiente: false }), chat(), sinResponder];
  api.get.mockImplementation((url) => {
    if (url === '/crm/actividad') return Promise.resolve({ data: { vendedores: VENDEDORES.map((v) => ({ ...v, dias: [] })) } });
    if (url.endsWith('/items')) return Promise.resolve({ data: { fecha: '2026-12-10', editable: true, items } });
    return Promise.resolve({ data: DIA });
  });
  api.put.mockImplementation((url, body) => {
    if (url.includes('/items/')) {
      const [, origen, id] = url.match(/items\/(\w+)\/(\d+)/);
      const previo = items.find((i) => i.origen === origen && i.id === Number(id));
      return Promise.resolve({ data: { ...previo, tipo: body.tipo, pendiente: body.tipo === null } });
    }
    return Promise.resolve({ data: { ...DIA, estado: 'cargado', ...body } });
  });
});

const filas = () => screen.getAllByRole('listitem');

describe('CrmMiDia', () => {
  it('shows an unanswered customer mail first, with a link to answer it and only the Listo close (key 0)', async () => {
    items = [
      llamada(),
      { origen: 'mail', id: 501, hora: '2026-12-10T13:30:00Z', contacto: 'Cliente Mail', atendida: false, clasificable: false, pendiente: true, tipo: null, requiere_respuesta: true, respondida: false, minutos_respuesta: null },
    ];
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    const mail = await screen.findByText('Cliente Mail');
    const fila = mail.closest('li');
    expect(filas()[0]).toBe(fila);
    expect(within(fila).getByText('Sin responder')).toBeInTheDocument();
    expect(within(fila).getByRole('link', { name: /Responder/ })).toHaveAttribute('href', '/mail?mensaje=501');
    expect(within(fila).getAllByRole('button').map((b) => b.textContent)).toEqual(['0 Listo (no requiere respuesta)']);
    fireEvent.click(fila);
    fireEvent.keyDown(window, { key: '9' }); // "Contactado por mail" is a chat's, never a mail's
    fireEvent.keyDown(window, { key: '0' });
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/mail/501', { tipo: 'no_correspondia' }),
    );
    expect(api.put).toHaveBeenCalledTimes(1);
  });


  it('shows the day counters with the median response time and the unanswered chats', async () => {
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    const resumen = await screen.findByRole('region', { name: 'Resumen del día' });
    expect(within(resumen).getByText('Sin clasificar').nextSibling).toHaveTextContent('4');
    expect(within(resumen).getByText('Sin responder').nextSibling).toHaveTextContent('1');
    expect(within(resumen).getByText('Respuesta WhatsApp').nextSibling).toHaveTextContent('12,5 min');
    expect(within(resumen).getByText('Respuesta mail').nextSibling).toHaveTextContent('—');
    expect(within(resumen).queryByText('Mediana de respuesta')).not.toBeInTheDocument();
    expect(within(resumen).getByText('Contacto efectivo').nextSibling).toHaveTextContent('1');
  });

  it('lists the unanswered chats first, marked, and an unanswered call without classes', async () => {
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    expect(filas()[0]).toHaveTextContent('Cliente Inventado');
    expect(filas()[0]).toHaveTextContent('Sin responder');
    expect(within(filas()[0]).getByRole('button', { name: /Listo \(no requiere respuesta\)/ })).toBeInTheDocument();
    expect(within(filas()[0]).queryByRole('button', { name: /Cotización/ })).not.toBeInTheDocument();
    const noAtendida = filas().find((f) => f.textContent.includes('No atendida'));
    expect(within(noAtendida).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('Ferretería Ficticia').closest('li')).toHaveTextContent('Respondió en 12 min');
  });

  it('says when a record adds no call, and only then', async () => {
    items = [llamada({ suma: true }), llamada({ id: 12, contacto: 'Tramo', suma: false, pendiente: false, tipo: 'cotizacion' })];
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    const tramo = (await screen.findByText('Tramo')).closest('li');
    expect(within(tramo).getByText('No suma en Llamadas')).toBeInTheDocument();
    expect(screen.getAllByText('No suma en Llamadas')).toHaveLength(1);
  });

  it('classifies the selected item with its number key and jumps to the next pending one', async () => {
    const user = userEvent.setup();
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    await user.click(screen.getByText('54911000000 01'));
    await user.keyboard('3');
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/llamada/10', { tipo: 'cotizacion' }));
    const fila = screen.getByText('54911000000 01').closest('li');
    await waitFor(() => expect(within(fila).getByRole('button', { name: /Cotización/ })).toHaveAttribute('aria-pressed', 'true'));
    expect(screen.getByText('Ferretería Ficticia').closest('li')).toHaveAttribute('aria-current', 'true');
    expect(api.get).toHaveBeenCalledTimes(3); // the counters are read again after the class
  });

  it('marks an unanswered chat as not needing an answer with the 0 key', async () => {
    const user = userEvent.setup();
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    await user.click(screen.getByText('Cliente Inventado'));
    await user.keyboard('0');
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/whatsapp/88', { tipo: 'no_correspondia' }));
  });

  it('marks an unanswered chat as contacted by mail with the 9 key', async () => {
    const user = userEvent.setup();
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    expect(within(filas()[0]).getByRole('button', { name: /Contactado por mail/ })).toBeInTheDocument();
    await user.click(screen.getByText('Cliente Inventado'));
    await user.keyboard('9');
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/whatsapp/88', { tipo: 'contactado_mail' }));
  });

  it('shows a closed chat with its mark, not as Sin responder, and pressing it again undoes it', async () => {
    const user = userEvent.setup();
    items = [{ ...sinResponder, tipo: 'contactado_mail', pendiente: false }];
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    expect(filas()[0]).not.toHaveTextContent('Sin responder');
    const marcado = within(filas()[0]).getByRole('button', { name: /Contactado por mail/ });
    expect(marcado).toHaveAttribute('aria-pressed', 'true');
    await user.click(marcado);
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/whatsapp/88', { tipo: null }));
  });

  it('says that the system closed a chat, and pressing the mark undoes it', async () => {
    const user = userEvent.setup();
    items = [{ ...sinResponder, tipo: 'no_correspondia', pendiente: false, closed_by_system: true }];
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    expect(filas()[0]).toHaveTextContent('Listo · lo marcó el sistema');
    await user.click(within(filas()[0]).getByRole('button', { name: /Listo/ }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/whatsapp/88', { tipo: null }));
  });

  it('moves with the arrows and clears a class with Supr', async () => {
    const user = userEvent.setup();
    items = [llamada({ tipo: 'seguimiento', pendiente: false }), chat()];
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('54911000000 01');
    await user.click(screen.getByText('Ferretería Ficticia'));
    await user.keyboard('{ArrowUp}{Delete}');
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/llamada/10', { tipo: null }));
  });

  it('keeps a day outside the correction window read-only', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation((url) =>
      Promise.resolve({ data: url.endsWith('/items') ? { fecha: '2026-12-10', editable: false, items } : DIA }),
    );
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText(/Solo lectura/);
    await user.click(screen.getByText('54911000000 01'));
    await user.keyboard('1');
    expect(api.put).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Guardar' })).toBeDisabled();
  });

  it('saves the manual part of the day', async () => {
    const user = userEvent.setup();
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    const manual = await screen.findByRole('region', { name: 'Carga manual' });
    await user.selectOptions(within(manual).getByLabelText('Segmento'), 'CORPO');
    await user.clear(within(manual).getByLabelText('Reuniones / visitas'));
    await user.type(within(manual).getByLabelText('Reuniones / visitas'), '2');
    await user.type(within(manual).getByLabelText('Emails'), '5');
    await user.type(within(manual).getByLabelText('Observaciones'), 'Visita a un cliente');
    await user.click(within(manual).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10', {
        segmento: 'CORPO',
        reuniones: 2,
        emails: 5,
        observaciones: 'Visita a un cliente',
      }),
    );
    expect(await within(manual).findByText('Guardado')).toBeInTheDocument();
  });
  it('says Sin interno when the seller has no Anura extension', async () => {
    api.get.mockImplementation((url) => {
      if (url.endsWith('/items')) return Promise.resolve({ data: { fecha: '2026-12-10', editable: true, items } });
      const sinInterno = { ...DIA };
      delete sinInterno.llamadas; // `llamadas` is left out when the seller has no Anura extension
      return Promise.resolve({ data: sinInterno });
    });
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    const resumen = await screen.findByRole('region', { name: 'Resumen del día' });
    expect(within(resumen).getByText('Llamadas').nextSibling).toHaveTextContent('Sin interno');
  });

  it('never opens a day after today from the date picker', async () => {
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    const fecha = screen.getByLabelText('Fecha');
    fireEvent.change(fecha, { target: { value: '2026-12-20' } }); // what the picker sends on a day after `max`
    expect(fecha).toHaveValue('2026-12-10');
    expect(api.get.mock.calls.some(([url]) => url.includes('2026-12-20'))).toBe(false);
  });

  it('shows the reason the API gives when a class is refused', async () => {
    const user = userEvent.setup();
    api.put.mockRejectedValueOnce({ response: { status: 422, data: { detail: 'Solo se clasifican las llamadas atendidas' } } });
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    await user.click(screen.getByText('54911000000 01'));
    await user.keyboard('1');
    expect(await screen.findByRole('alert')).toHaveTextContent('Solo se clasifican las llamadas atendidas');
  });

  it('keeps a saved class when only the counters fail to reload', async () => {
    const user = userEvent.setup();
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    api.get.mockRejectedValueOnce(new Error('network'));
    await user.click(screen.getByText('54911000000 01'));
    await user.keyboard('2');
    const alerta = await screen.findByRole('alert');
    expect(alerta).toHaveTextContent('Clasificado, pero no se pudieron actualizar los contadores.');
    expect(alerta).not.toHaveTextContent('No se pudo clasificar');
    expect(within(screen.getByText('54911000000 01').closest('li')).getByRole('button', { name: /Prospecto nuevo/ })).toHaveAttribute('aria-pressed', 'true');
  });

  it('ignores the class keys on an unanswered chat and the 0 key on a call', async () => {
    const user = userEvent.setup();
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    await user.click(screen.getByText('Cliente Inventado'));
    await user.keyboard('3');
    await user.click(screen.getByText('54911000000 01'));
    await user.keyboard('0');
    expect(api.put).not.toHaveBeenCalled();
  });
  it('a class answered after a day change leaves the new day on screen', async () => {
    const user = userEvent.setup();
    const ayer = [chat({ id: 99, contacto: 'Contacto de Ayer' })];
    api.get.mockImplementation((url) => {
      if (url.endsWith('/items')) {
        const deAyer = url.includes('2026-12-09');
        return Promise.resolve({ data: { fecha: deAyer ? '2026-12-09' : '2026-12-10', editable: true, items: deAyer ? ayer : items } });
      }
      return Promise.resolve({ data: DIA });
    });
    let soltar;
    api.put.mockImplementationOnce(() => new Promise((resolve) => (soltar = resolve)));
    render(<CrmMiDia />, { wrapper: MemoryRouter });
    await screen.findByText('Cliente Inventado');
    await user.click(screen.getByText('54911000000 01'));
    await user.keyboard('3');
    await user.click(screen.getByRole('button', { name: 'Día anterior' }));
    await screen.findByText('Contacto de Ayer');
    const lecturas = api.get.mock.calls.length;
    soltar({ data: { ...items[0], tipo: 'cotizacion', pendiente: false } });
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.getByText('Contacto de Ayer')).toBeInTheDocument();
    expect(screen.queryByText('54911000000 01')).not.toBeInTheDocument();
    expect(api.get.mock.calls.slice(lecturas).some(([url]) => url === '/crm/actividad/2026-12-10')).toBe(false);
  });

  describe('another seller (crm.ver_equipo)', () => {
    const pedidos = (path) => api.get.mock.calls.filter(([url]) => url === path);

    it('without crm.ver_equipo there is no seller selector and only your own day is read', async () => {
      render(<CrmMiDia />);
      await screen.findByRole('region', { name: 'Resumen del día' });
      expect(screen.queryByRole('combobox', { name: 'Vendedor' })).not.toBeInTheDocument();
      expect(pedidos('/crm/actividad')).toHaveLength(0);
      expect(pedidos('/crm/actividad/2026-12-10/items')).toEqual([['/crm/actividad/2026-12-10/items']]);
    });

    it('a viewer who is not a seller opens the first seller, acts on their day and has no manual block', async () => {
      permisos = ['crm.ver_equipo'];
      render(<CrmMiDia />);
      const selector = await screen.findByRole('combobox', { name: 'Vendedor' });
      await waitFor(() => expect(selector).toHaveValue('5'));
      await screen.findByRole('region', { name: 'Resumen del día' });
      const deCinco = [{ params: { usuario_id: 5 } }];
      expect(pedidos('/crm/actividad/2026-12-10/items')).toEqual([['/crm/actividad/2026-12-10/items', ...deCinco]]);
      expect(screen.queryByRole('region', { name: 'Carga manual' })).not.toBeInTheDocument();
      await userEvent.click(within(filas()[0]).getByRole('button', { name: /Contactado por mail/ }));
      await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/whatsapp/88', { tipo: 'contactado_mail' }, ...deCinco));
    });

    it('a viewer listed as a seller but without a day of their own is never offered to themselves', async () => {
      permisos = ['crm.ver_equipo'];
      api.get.mockImplementation((url) => {
        if (url === '/crm/actividad') return Promise.resolve({ data: { vendedores: [{ usuario_id: YO, nombre: 'Yo Inventado', dias: [] }, ...VENDEDORES] } });
        if (url.endsWith('/items')) return Promise.resolve({ data: { fecha: '2026-12-10', editable: true, items } });
        return Promise.resolve({ data: DIA });
      });
      render(<CrmMiDia />);
      const selector = await screen.findByRole('combobox', { name: 'Vendedor' });
      await waitFor(() => expect(selector).toHaveValue('5'));
      expect(within(selector).queryByRole('option', { name: 'Yo Inventado' })).not.toBeInTheDocument();
      await screen.findByRole('region', { name: 'Resumen del día' });
    });

    it('with a day of your own you can always open it, also when the team list leaves you out', async () => {
      permisos = ['crm.cargar_actividad', 'crm.ver_equipo'];
      render(<CrmMiDia />);
      const selector = await screen.findByRole('combobox', { name: 'Vendedor' });
      expect(selector).toHaveValue(String(YO));
      expect(within(selector).getByRole('option', { name: 'Mi día' })).toBeInTheDocument();
      expect(await screen.findByRole('region', { name: 'Carga manual' })).toBeInTheDocument();
      expect(pedidos('/crm/actividad/2026-12-10/items')).toEqual([['/crm/actividad/2026-12-10/items']]);
    });

    it('a seller with crm.ver_equipo opens their own day and switches to another seller', async () => {
      permisos = ['crm.cargar_actividad', 'crm.ver_equipo'];
      api.get.mockImplementation((url) => {
        if (url === '/crm/actividad') return Promise.resolve({ data: { vendedores: [{ usuario_id: YO, nombre: 'Yo Inventado', dias: [] }, ...VENDEDORES] } });
        if (url.endsWith('/items')) return Promise.resolve({ data: { fecha: '2026-12-10', editable: true, items } });
        return Promise.resolve({ data: DIA });
      });
      render(<CrmMiDia />);
      const selector = await screen.findByRole('combobox', { name: 'Vendedor' });
      expect(selector).toHaveValue(String(YO));
      expect(await screen.findByRole('region', { name: 'Carga manual' })).toBeInTheDocument();
      fireEvent.change(selector, { target: { value: '6' } });
      await waitFor(() =>
        expect(pedidos('/crm/actividad/2026-12-10/items')).toContainEqual(['/crm/actividad/2026-12-10/items', { params: { usuario_id: 6 } }]),
      );
      expect(screen.queryByRole('region', { name: 'Carga manual' })).not.toBeInTheDocument();
    });

    it('a save that answers after switching seller never paints the old seller on the new one', async () => {
      permisos = ['crm.ver_equipo'];
      const deSeis = [llamada({ id: 60, contacto: '54911000000 60' })];
      api.get.mockImplementation((url, opciones) => {
        if (url === '/crm/actividad') return Promise.resolve({ data: { vendedores: VENDEDORES.map((v) => ({ ...v, dias: [] })) } });
        const suyos = opciones?.params?.usuario_id === 6 ? deSeis : items;
        if (url.endsWith('/items')) return Promise.resolve({ data: { fecha: '2026-12-10', editable: true, items: suyos } });
        return Promise.resolve({ data: DIA });
      });
      let soltar;
      api.put.mockImplementationOnce(() => new Promise((ok) => (soltar = ok)));
      render(<CrmMiDia />);
      const selector = await screen.findByRole('combobox', { name: 'Vendedor' });
      await waitFor(() => expect(filas()).toHaveLength(items.length));
      await userEvent.click(within(filas()[0]).getByRole('button', { name: /Contactado por mail/ }));
      fireEvent.change(selector, { target: { value: '6' } });
      await waitFor(() => expect(filas()).toHaveLength(1));
      soltar({ data: { ...sinResponder, tipo: 'contactado_mail', pendiente: false } });
      await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
      expect(filas()).toHaveLength(1);
      expect(filas()[0]).toHaveTextContent('54911000000 60');
    });
  });
});
