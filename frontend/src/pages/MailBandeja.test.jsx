/**
 * CRM → Mail: the user's mailboxes, the list newest first with mailbox / folder / search filters through the API,
 * and a message read with its quoted text trimmed, its sanitized HTML (no script, no remote image), attachments and
 * thread. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import MailBandeja from './MailBandeja';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
const permisos = new Set(['mail.ver', 'mail.escribir', 'clientes.editar_contacto']);
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => permisos.has(p) }) }));

const abrir = (ruta = '/mail') =>
  render(
    <MemoryRouter initialEntries={[ruta]}>
      <MailBandeja />
    </MemoryRouter>,
  );

const RESUMEN = {
  id: 11,
  buzon_id: 1,
  entrante: true,
  de: 'cliente@example.org',
  de_nombre: 'Cliente Ejemplo',
  para: ['ventas@example.com'],
  asunto: 'Consulta de stock',
  fecha: '2026-12-14T13:00:00Z',
  tiene_adjuntos: true,
  hilo_id: '<h1@example.org>',
  extracto: '¿Tienen stock?',
  contraparte: 'cliente@example.org',
  vinculo: null,
};

const COMPLETO = {
  ...RESUMEN,
  cc: [],
  texto: '¿Tienen stock?\n> viejo',
  texto_visible: '¿Tienen stock?',
  html: '<p>Hola <b>equipo</b></p><script>window.x=1</script><img src="https://tracker.example.org/p.gif">',
  adjuntos: [{ indice: 0, nombre: 'lista.pdf', tipo: 'application/pdf', tamano: 2048 }],
  hilo: [RESUMEN, { ...RESUMEN, id: 12, entrante: false, asunto: 'Re: Consulta de stock' }],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) => {
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 1, mensajes: [RESUMEN] } });
    if (url === '/mail/mensajes/11') return Promise.resolve({ data: COMPLETO });
    return Promise.reject(new Error(url));
  });
});

describe('MailBandeja', () => {
  it('lists the mail and filters through the API', async () => {
    abrir();
    expect(await screen.findByText('Consulta de stock')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Buzón'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Enviados' }));
    fireEvent.change(screen.getByLabelText('Buscar'), { target: { value: 'stock' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/mail/mensajes', {
        params: { buzon_id: 1, carpeta: 'enviados', q: 'stock', offset: 0, limit: 50 },
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Sin vincular' }));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/mail/mensajes', {
        params: { buzon_id: 1, carpeta: 'enviados', q: 'stock', vinculo: 'sin_vincular', offset: 0, limit: 50 },
      }),
    );
  });

  it('opens the message given in the address (from a ficha)', async () => {
    abrir('/mail?mensaje=11');
    expect(await screen.findByRole('article')).toHaveTextContent('¿Tienen stock?');
  });

  it('links an unlinked mail to a customer and shows the link', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/mail/vincular/clientes') return Promise.resolve({ data: [{ id: 100, nombre: 'Cliente GBP SA' }] });
      if (url === '/mail/mensajes/11') return Promise.resolve({ data: COMPLETO });
      if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 1, mensajes: [RESUMEN] } });
      return Promise.resolve({ data: [] });
    });
    api.post.mockResolvedValue({ data: { ...COMPLETO, vinculo: { tipo: 'cliente', id: 100, nombre: 'Cliente GBP SA' } } });
    abrir();
    fireEvent.click(await screen.findByText('Consulta de stock'));
    await screen.findByRole('article');
    expect(screen.queryByRole('button', { name: 'Vincular a proveedor' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Vincular a cliente' }));
    fireEvent.change(screen.getByLabelText('Buscar cliente'), { target: { value: 'cliente' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Cliente GBP SA' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/mensajes/11/vincular', { cliente_cust_id: 100 }));
    expect(await screen.findAllByText('Cliente: Cliente GBP SA')).toHaveLength(2); // the reader and the list row
  });

  it('replies from the reader and lists my drafts', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/mail/borradores')
        return Promise.resolve({ data: [{ id: 3, buzon_id: 1, para: ['x@example.org'], cc: [], asunto: 'Borrador uno', cuerpo: '', origen: 'mcp', en_respuesta_a: null }] });
      if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
      if (url === '/mail/mensajes/11') return Promise.resolve({ data: COMPLETO });
      return Promise.resolve({ data: { total: 1, mensajes: [RESUMEN] } });
    });
    abrir();
    fireEvent.click(await screen.findByText('Consulta de stock'));
    await screen.findByRole('article');
    fireEvent.click(screen.getByRole('button', { name: 'Responder' }));
    expect(screen.getByLabelText('Para')).toHaveValue('cliente@example.org');
    expect(screen.getByLabelText('Asunto')).toHaveValue('Re: Consulta de stock');
    fireEvent.click(screen.getByRole('button', { name: 'Borradores' }));
    fireEvent.click(await screen.findByRole('button', { name: /Borrador uno/ }));
    expect(screen.getByLabelText('Para')).toHaveValue('x@example.org');
  });

  it('reads a message: new text first, sanitized original, attachments and thread', async () => {
    abrir();
    fireEvent.click(await screen.findByText('Consulta de stock'));
    const lector = await screen.findByRole('article');
    expect(lector).toHaveTextContent('¿Tienen stock?');
    expect(lector).not.toHaveTextContent('viejo');
    fireEvent.click(screen.getByRole('button', { name: /Ver original/ }));
    const original = screen.getByTestId('mail-html');
    expect(original.innerHTML).toContain('<b>equipo</b>');
    expect(original.innerHTML).not.toContain('script');
    expect(original.innerHTML).not.toContain('tracker.example.org');
    expect(screen.getByRole('button', { name: /lista.pdf/ })).toBeInTheDocument();
    expect(screen.getByText('Re: Consulta de stock')).toBeInTheDocument();
  });
});
