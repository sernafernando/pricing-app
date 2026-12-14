/**
 * CRM → Mail: the user's mailboxes, the list newest first with mailbox / folder / search filters through the API,
 * and a message read with its quoted text trimmed, its sanitized HTML (no script, no remote image), attachments and
 * thread. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import MailBandeja from './MailBandeja';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));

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
    render(<MailBandeja />);
    expect(await screen.findByText('Consulta de stock')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Buzón'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Enviados' }));
    fireEvent.change(screen.getByLabelText('Buscar'), { target: { value: 'stock' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/mail/mensajes', {
        params: { buzon_id: 1, carpeta: 'enviados', q: 'stock', offset: 0, limit: 50 },
      }),
    );
  });

  it('reads a message: new text first, sanitized original, attachments and thread', async () => {
    render(<MailBandeja />);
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
