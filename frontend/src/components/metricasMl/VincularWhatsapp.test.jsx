/**
 * Linker A (WAHA stage 1 PR3, owner L13, L19): from a customer's detail, a search-as-you-type box over the WhatsApp
 * chat numbers not linked yet, by digits or WhatsApp contact name. One click links the number to the customer; the
 * answer carries the customer's contacts (the chat's phone among them) and the number leaves the results.
 * Invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import VincularWhatsapp from './VincularWhatsapp';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const NUMEROS = [
  { chat_id: 1, telefono: '5491100000001', nombre: 'José Pérez', telefono_whatsapp: 'Ventas', estado: 'pendiente', volvio_a_escribir: false },
  { chat_id: 2, telefono: '5491100000002', nombre: null, telefono_whatsapp: 'Ventas', estado: 'prospecto', volvio_a_escribir: false },
];
const CLIENTE = { telefonos: [{ id: 9, valor: '+5491100000001', fuente: 'whatsapp' }], emails: [], vendedor: null };

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  api.get.mockResolvedValue({ data: NUMEROS });
});

describe('VincularWhatsapp', () => {
  it('searches the unlinked numbers as you type and shows the WhatsApp name', async () => {
    render(<VincularWhatsapp cust="100" onChange={vi.fn()} />);
    expect(api.get).not.toHaveBeenCalled();
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar número o nombre de WhatsApp' }), 'jose');
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/whatsapp/numeros', { params: { q: 'jose' } }));
    expect(await screen.findByText('+5491100000001 · José Pérez')).toBeInTheDocument();
    expect(screen.getByText('+5491100000002 · Sin nombre')).toBeInTheDocument();
    expect(screen.getByText('Prospecto')).toBeInTheDocument();
  });

  it('links one click, hands the customer data on and drops the number from the results', async () => {
    api.post.mockResolvedValue({ data: { numero: { ...NUMEROS[0], estado: 'vinculado' }, cliente: CLIENTE } });
    const onChange = vi.fn();
    render(<VincularWhatsapp cust="100" onChange={onChange} />);
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar número o nombre de WhatsApp' }), '1100');
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 100 });
    expect(onChange).toHaveBeenCalledWith(CLIENTE);
    expect(screen.queryByText('+5491100000001 · José Pérez')).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent('Chat +5491100000001 vinculado');
  });

  it('says why a link failed', async () => {
    api.post.mockRejectedValue({ response: { data: { error: { message: 'El chat ya está vinculado: desvinculalo primero' } } } });
    render(<VincularWhatsapp cust="100" onChange={vi.fn()} />);
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar número o nombre de WhatsApp' }), '1100');
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000002' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('El chat ya está vinculado: desvinculalo primero');
  });

  it('tells when nothing matches', async () => {
    api.get.mockResolvedValue({ data: [] });
    render(<VincularWhatsapp cust="100" onChange={vi.fn()} />);
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar número o nombre de WhatsApp' }), 'zzz');
    expect(await screen.findByText('Ningún número sin vincular coincide')).toBeInTheDocument();
  });

  it('clears a search error once a later search works', async () => {
    api.get.mockRejectedValueOnce({ response: { data: { error: { message: 'Falló la búsqueda' } } } });
    render(<VincularWhatsapp cust="100" onChange={vi.fn()} />);
    const caja = screen.getByRole('searchbox', { name: 'Buscar número o nombre de WhatsApp' });
    await userEvent.type(caja, 'jo');
    expect(await screen.findByRole('alert')).toHaveTextContent('Falló la búsqueda');
    await userEvent.type(caja, 'se');
    expect(await screen.findByText('+5491100000001 · José Pérez')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('keeps the link done when the search is cleared while it was saving', async () => {
    let responder;
    api.post.mockReturnValue(new Promise((resolve) => (responder = resolve)));
    const onChange = vi.fn();
    render(<VincularWhatsapp cust="100" onChange={onChange} />);
    const caja = screen.getByRole('searchbox', { name: 'Buscar número o nombre de WhatsApp' });
    await userEvent.type(caja, 'jose');
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    await userEvent.clear(caja);
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Números sin vincular' })).toBeNull());
    responder({ data: { numero: {}, cliente: { telefonos: [], emails: [] } } });
    expect(await screen.findByRole('status')).toHaveTextContent('Chat +5491100000001 vinculado');
    expect(onChange).toHaveBeenCalled();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
