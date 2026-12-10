/**
 * CRM → Mi día (D4a PR 3, plan crm-d4-plan.md §9 + L5, contract of feat/crm-actividad-llamadas @75176b0c2): the
 * seller's calls and WhatsApp conversations of the day, classified from the keyboard, unanswered chats first, read-only
 * days past the window. Mocked API; invented numbers and contacts.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import CrmMiDia from './CrmMiDia';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));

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

let items;
afterEach(() => vi.useRealTimers());
beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-10T15:00:00Z')); // noon in Buenos Aires: the page opens on 2026-12-10
  items = [llamada(), llamada({ id: 11, contacto: '54911000000 02', direccion: 'OUT', atendida: false, clasificable: false, pendiente: false }), chat(), sinResponder];
  api.get.mockImplementation(() => Promise.resolve({ data: { fecha: '2026-12-10', editable: true, items } }));
  api.put.mockImplementation((url, body) => {
    const [, origen, id] = url.match(/items\/(\w+)\/(\d+)/);
    const previo = items.find((i) => i.origen === origen && i.id === Number(id));
    return Promise.resolve({ data: { ...previo, tipo: body.tipo, pendiente: body.tipo === null } });
  });
});

const filas = () => screen.getAllByRole('listitem');

describe('CrmMiDia', () => {
  it('lists the unanswered chats first, marked, and an unanswered call without classes', async () => {
    render(<CrmMiDia />);
    await screen.findByText('Cliente Inventado');
    expect(filas()[0]).toHaveTextContent('Cliente Inventado');
    expect(filas()[0]).toHaveTextContent('Sin responder');
    expect(within(filas()[0]).getByRole('button', { name: /No correspondía responder/ })).toBeInTheDocument();
    expect(within(filas()[0]).queryByRole('button', { name: /Cotización/ })).not.toBeInTheDocument();
    const noAtendida = filas().find((f) => f.textContent.includes('No atendida'));
    expect(within(noAtendida).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.getByText('Ferretería Ficticia').closest('li')).toHaveTextContent('Respondió en 12 min');
  });

  it('classifies the selected item with its number key and jumps to the next pending one', async () => {
    const user = userEvent.setup();
    render(<CrmMiDia />);
    await screen.findByText('Cliente Inventado');
    await user.click(screen.getByText('54911000000 01'));
    await user.keyboard('3');
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/llamada/10', { tipo: 'cotizacion' }));
    const fila = screen.getByText('54911000000 01').closest('li');
    await waitFor(() => expect(within(fila).getByRole('button', { name: /Cotización/ })).toHaveAttribute('aria-pressed', 'true'));
    expect(screen.getByText('Ferretería Ficticia').closest('li')).toHaveAttribute('aria-current', 'true');
  });

  it('marks an unanswered chat as not needing an answer with the 0 key', async () => {
    const user = userEvent.setup();
    render(<CrmMiDia />);
    await screen.findByText('Cliente Inventado');
    await user.click(screen.getByText('Cliente Inventado'));
    await user.keyboard('0');
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/whatsapp/88', { tipo: 'no_correspondia' }));
  });

  it('moves with the arrows and clears a class with Supr', async () => {
    const user = userEvent.setup();
    items = [llamada({ tipo: 'seguimiento', pendiente: false }), chat()];
    render(<CrmMiDia />);
    await screen.findByText('54911000000 01');
    await user.click(screen.getByText('Ferretería Ficticia'));
    await user.keyboard('{ArrowUp}{Delete}');
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/crm/actividad/2026-12-10/items/llamada/10', { tipo: null }));
  });

  it('keeps a day outside the correction window read-only', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(() => Promise.resolve({ data: { fecha: '2026-12-10', editable: false, items } }));
    render(<CrmMiDia />);
    await screen.findByText(/Solo lectura/);
    await user.click(screen.getByText('54911000000 01'));
    await user.keyboard('1');
    expect(api.put).not.toHaveBeenCalled();
  });

});
