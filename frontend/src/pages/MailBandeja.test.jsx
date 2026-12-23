/**
 * CRM → Mail: the user's mailboxes, the list newest first with mailbox / folder / search filters through the API,
 * and a message read with its quoted text trimmed, its sanitized HTML (no script, no remote image), attachments and
 * thread. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { Link, MemoryRouter } from 'react-router-dom';
import MailBandeja from './MailBandeja';
import ComposeWindow from '../components/mail/ComposeWindow';
import { emptyCompose, useMailComposeStore } from '../store/mailComposeStore';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
const sse = vi.hoisted(() => ({ handlers: {} }));
vi.mock('../hooks/useSSEChannel', () => ({
  useSSEChannel: (channel, handler) => {
    sse.handlers[channel] = handler;
  },
}));
const permisos = new Set(['mail.ver', 'mail.escribir', 'clientes.editar_contacto']);
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => permisos.has(p) }) }));

// A list row (the reader repeats the subject).
const filaDe = (asunto) => screen.getAllByText(asunto).map((e) => e.closest('button[data-leido]')).find(Boolean);

const abrir = (ruta = '/mail') =>
  render(
    <MemoryRouter initialEntries={[ruta]}>
      <MailBandeja />
      <ComposeWindow />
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
  leido: false,
  contraparte: 'cliente@example.org',
  vinculo: null,
};

const COMPLETO = {
  ...RESUMEN,
  leido: true,
  cc: [],
  texto: '¿Tienen stock?\n> viejo',
  texto_visible: '¿Tienen stock?',
  html: '<p>Hola <b>equipo</b></p><script>window.x=1</script><img src="https://tracker.example.org/p.gif">',
  adjuntos: [{ indice: 0, nombre: 'lista.pdf', tipo: 'application/pdf', tamano: 2048 }],
  hilo: [RESUMEN, { ...RESUMEN, id: 12, entrante: false, asunto: 'Re: Consulta de stock' }],
};

beforeEach(() => {
  vi.clearAllMocks();
  useMailComposeStore.setState(emptyCompose);
  api.get.mockImplementation((url) => {
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 1, mensajes: [RESUMEN] } });
    if (url === '/mail/mensajes/11') return Promise.resolve({ data: COMPLETO });
    if (url === '/mail/carpetas')
      return Promise.resolve({
        data: [
          { buzon_id: 1, nombre: 'INBOX', delimitador: '.', papelera: false, enviados: false, no_leidos: 0 },
          { buzon_id: 1, nombre: 'INBOX.spam', delimitador: '.', papelera: false, enviados: false, no_leidos: 2 },
        ],
      });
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

  it('shows a server folder of the tree with its unread count (mail-todas-las-carpetas S2)', async () => {
    abrir();
    const spam = await screen.findByRole('button', { name: 'spam' });
    expect(within(spam).getByLabelText('2 sin leer')).toBeInTheDocument();
    fireEvent.click(spam);
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/mail/mensajes', {
        params: { buzon_id: 1, carpeta_servidor: 'INBOX.spam', offset: 0, limit: 50 },
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Recibidos' }));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/mail/mensajes', { params: { buzon_id: 1, carpeta: 'recibidos', offset: 0, limit: 50 } }),
    );
  });

  it('opens the message given in the address (from a ficha)', async () => {
    abrir('/mail?mensaje=11');
    expect(await screen.findByRole('article')).toHaveTextContent('¿Tienen stock?');
  });

  it('opens it again when the same link is followed again (the top bar)', async () => {
    render(
      <MemoryRouter initialEntries={['/mail']}>
        <Link to="/mail?mensaje=11">Aviso</Link>
        <MailBandeja />
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole('link', { name: 'Aviso' }));
    await screen.findByRole('article');
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar mail' }));
    await waitFor(() => expect(screen.queryByRole('article')).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole('link', { name: 'Aviso' }));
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
    // A popover anchored to its button: closed until asked for, and only the kinds the user may link.
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Vincular/ }));
    expect(screen.getByRole('dialog', { name: 'Vincular cliente@example.org' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Vincular a proveedor' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Vincular a cliente' }));
    fireEvent.change(screen.getByLabelText('Buscar cliente'), { target: { value: 'cliente' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Cliente GBP SA' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/mensajes/11/vincular', { cliente_cust_id: 100 }));
    expect(await screen.findAllByRole('img', { name: 'Cliente: Cliente GBP SA' })).toHaveLength(2); // the reader and the list row
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('a draft always opens with its current text, also right after saving it', async () => {
    const draft = { id: 3, buzon_id: 1, para: ['x@example.org'], cc: [], bcc: [], asunto: 'Viejo', cuerpo: '', origen: 'pricing', en_respuesta_a: null };
    let drafts = [draft];
    api.get.mockImplementation((url) => {
      if (url === '/mail/borradores') return Promise.resolve({ data: drafts });
      if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
      if (url === '/mail/carpetas') return Promise.resolve({ data: [] });
      return Promise.resolve({ data: { total: 0, mensajes: [] } });
    });
    api.put.mockImplementation((url, { asunto }) => {
      drafts = [{ ...draft, asunto }];
      return Promise.resolve({ data: drafts[0] });
    });
    abrir();
    fireEvent.click(screen.getByRole('button', { name: 'Borradores' }));
    fireEvent.click(await screen.findByRole('button', { name: /Viejo/ }));
    fireEvent.change(await screen.findByLabelText('Asunto'), { target: { value: 'Corregido' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar borrador' }));
    const row = await screen.findByRole('button', { name: /Corregido/ }); // the list shows it too
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar' }));
    drafts = [{ ...draft, asunto: 'Corregido por la IA' }]; // changed elsewhere since the list loaded
    fireEvent.click(row);
    expect(await screen.findByLabelText('Asunto')).toHaveValue('Corregido por la IA');
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar' }));
    drafts = []; // sent or deleted elsewhere
    fireEvent.click(screen.getByRole('button', { name: /Corregido por la IA/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Ese borrador ya no está');
    expect(screen.queryByRole('form', { name: 'Redactar mail' })).not.toBeInTheDocument();
  });

  it('with a slow answer, the last draft clicked is the one that opens, and a closed list stays closed', async () => {
    const draft = (id, asunto) => ({ id, buzon_id: 1, para: [], cc: [], bcc: [], asunto, cuerpo: '', origen: 'pricing', en_respuesta_a: null });
    const data = [draft(3, 'Uno'), draft(4, 'Dos')];
    const answers = [];
    let slow = false;
    api.get.mockImplementation((url) => {
      if (url === '/mail/borradores') return slow ? new Promise((resolve) => answers.push(() => resolve({ data }))) : Promise.resolve({ data });
      if (url === '/mail/mis-buzones') return Promise.resolve({ data: [] });
      if (url === '/mail/carpetas') return Promise.resolve({ data: [] });
      return Promise.resolve({ data: { total: 0, mensajes: [] } });
    });
    abrir();
    fireEvent.click(screen.getByRole('button', { name: 'Borradores' }));
    await screen.findByRole('button', { name: /Uno/ });
    slow = true;
    fireEvent.click(screen.getByRole('button', { name: /Uno/ }));
    fireEvent.click(screen.getByRole('button', { name: /Dos/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Recibidos' }));
    await act(async () => answers[1]());
    await act(async () => answers[0]());
    expect(screen.getByLabelText('Asunto')).toHaveValue('Dos');
    expect(screen.queryByRole('list', { name: 'Borradores' })).not.toBeInTheDocument();
  });

  it('replies from the reader and lists my drafts', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/mail/carpetas') return Promise.resolve({ data: [] });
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
    expect(screen.getByRole('button', { name: 'cliente@example.org' })).toBeInTheDocument();
    expect(screen.getByLabelText('Asunto')).toHaveValue('Re: Consulta de stock');
    fireEvent.click(screen.getByRole('button', { name: 'Borradores' }));
    fireEvent.click(await screen.findByRole('button', { name: /Borrador uno/ }));
    expect(await screen.findByRole('button', { name: 'x@example.org' })).toBeInTheDocument();
  });

  it('a sent mail shows its hidden recipients (CCO) to the sender', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/mail/carpetas') return Promise.resolve({ data: [] });
      if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
      if (url === '/mail/mensajes/11') return Promise.resolve({ data: { ...COMPLETO, entrante: false, bcc: ['jefe@example.org'] } });
      return Promise.resolve({ data: { total: 1, mensajes: [RESUMEN] } });
    });
    abrir();
    fireEvent.click(await screen.findByText('Consulta de stock'));
    expect(await screen.findByRole('article')).toHaveTextContent('CCO: jefe@example.org');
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

  it('keeps showing the new text of a text-only mail after Ver original (as before the grouped view)', async () => {
    const normal = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/mail/mensajes/11' ? Promise.resolve({ data: { ...COMPLETO, html: null } }) : normal(url)));
    abrir();
    fireEvent.click(await screen.findByText('Consulta de stock'));
    fireEvent.click(await screen.findByRole('button', { name: 'Ver original' }));
    expect(screen.getByRole('article')).not.toHaveTextContent('viejo');
  });

  describe('downloading an attachment (mail-attachments-formatting S1)', () => {
    const URL_ADJUNTO = '/mail/mensajes/11/adjuntos/0';
    let bajados;

    // The mail opened with `adjunto` as its only attachment, and the download answering with `respuesta`.
    const abrirCon = async (adjunto, respuesta) => {
      api.get.mockImplementation((url) => {
        if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
        if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 1, mensajes: [RESUMEN] } });
        if (url === '/mail/mensajes/11') return Promise.resolve({ data: { ...COMPLETO, adjuntos: [adjunto] } });
        if (url === URL_ADJUNTO) return respuesta();
        return Promise.reject(new Error(url));
      });
      abrir();
      fireEvent.click(await screen.findByText('Consulta de stock'));
      await screen.findByRole('article');
    };

    beforeEach(() => {
      bajados = [];
      URL.createObjectURL = vi.fn(() => 'blob:adjunto');
      URL.revokeObjectURL = vi.fn();
      vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function guardar() {
        bajados.push({ href: this.href, download: this.download });
      });
    });

    const archivo = new Blob(['bytes'], { type: 'image/png' });
    const disposicion = (nombre) => `attachment; filename="${nombre}"; filename*=UTF-8''${encodeURIComponent(nombre)}`;

    it('saves an unnamed part with the name the server gives it, not an extensionless one', async () => {
      await abrirCon({ indice: 0, nombre: null, tipo: 'image/png', tamano: 2048 }, () =>
        Promise.resolve({ data: archivo, headers: { 'content-disposition': disposicion('adjunto-1.png') } }),
      );
      fireEvent.click(screen.getByRole('button', { name: /adjunto 1/ }));
      await waitFor(() => expect(bajados).toEqual([{ href: 'blob:adjunto', download: 'adjunto-1.png' }]));
      expect(api.get).toHaveBeenCalledWith(URL_ADJUNTO, { responseType: 'blob' });
      expect(URL.createObjectURL).toHaveBeenCalledWith(archivo); // the bytes as received
    });

    it('keeps the UTF-8 name of a named file', async () => {
      await abrirCon({ indice: 0, nombre: 'factura – €.pdf', tipo: 'application/pdf', tamano: 2048 }, () =>
        Promise.resolve({ data: archivo, headers: { 'content-disposition': 'attachment; filename="factura ? ?.pdf"; filename*=UTF-8\'\'factura%20%E2%80%93%20%E2%82%AC.pdf' } }),
      );
      fireEvent.click(screen.getByRole('button', { name: /factura/ }));
      await waitFor(() => expect(bajados).toEqual([{ href: 'blob:adjunto', download: 'factura – €.pdf' }]));
    });

    it('still saves an ordinary named file under its name without the header', async () => {
      await abrirCon(COMPLETO.adjuntos[0], () => Promise.resolve({ data: archivo, headers: {} }));
      fireEvent.click(screen.getByRole('button', { name: /lista.pdf/ }));
      await waitFor(() => expect(bajados).toEqual([{ href: 'blob:adjunto', download: 'lista.pdf' }]));
    });

    it('numbers an unnamed part as the reader lists it when the header is missing', async () => {
      await abrirCon({ indice: 0, nombre: null, tipo: null, tamano: null }, () => Promise.resolve({ data: archivo, headers: {} }));
      fireEvent.click(screen.getByRole('button', { name: /adjunto 1/ }));
      await waitFor(() => expect(bajados).toEqual([{ href: 'blob:adjunto', download: 'adjunto-1' }]));
    });

    it("shows the server's reason, which arrives as a Blob, when the download fails", async () => {
      const motivo = 'El mail se está moviendo de carpeta: el adjunto se puede bajar en un par de minutos';
      await abrirCon(COMPLETO.adjuntos[0], () =>
        Promise.reject({ response: { status: 409, data: new Blob([JSON.stringify({ detail: motivo })], { type: 'application/json' }) } }),
      );
      fireEvent.click(screen.getByRole('button', { name: /lista.pdf/ }));
      expect(await screen.findByText(motivo)).toBeInTheDocument();
      expect(bajados).toEqual([]);
    });

    it('keeps the generic message when the failure carries no readable reason', async () => {
      await abrirCon(COMPLETO.adjuntos[0], () => Promise.reject({ response: { status: 502, data: new Blob(['<html>'], { type: 'text/html' }) } }));
      fireEvent.click(screen.getByRole('button', { name: /lista.pdf/ }));
      expect(await screen.findByText('No se pudo bajar el adjunto')).toBeInTheDocument();
    });
  });

  it('updates by itself when mail arrives, keeping the folder, the open mail and the scroll', async () => {
    // Owner 15/12: "no actualiza sola la sección, si no refresheo yo no trae nada".
    abrir();
    fireEvent.click(await screen.findByText('Consulta de stock'));
    await screen.findByRole('article');
    fireEvent.click(screen.getByRole('button', { name: 'Recibidos' }));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/mail/mensajes', { params: { carpeta: 'recibidos', offset: 0, limit: 50 } }),
    );
    const lista = filaDe('Consulta de stock').closest('ul');
    lista.scrollTop = 120;
    const nuevo = { ...RESUMEN, id: 13, asunto: 'Pedido nuevo', fecha: '2026-12-15T13:00:00Z' };
    api.get.mockImplementation((url) => {
      if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 2, mensajes: [nuevo, RESUMEN] } });
      if (url === '/mail/mensajes/11') return Promise.resolve({ data: COMPLETO });
      return Promise.resolve({ data: [] });
    });
    const aperturas = () => api.get.mock.calls.filter(([url]) => url === '/mail/mensajes/11').length;
    const abiertasAntes = aperturas();
    act(() => sse.handlers['mail:nuevo']({ channel: 'mail:nuevo', data: { hint: 'reload' } }));
    expect(await screen.findByText('Pedido nuevo')).toBeInTheDocument();
    expect(api.get).toHaveBeenLastCalledWith('/mail/mensajes', { params: { carpeta: 'recibidos', offset: 0, limit: 50 } });
    expect(screen.getByRole('article')).toHaveTextContent('¿Tienen stock?'); // still open
    expect(filaDe('Pedido nuevo').closest('ul')).toBe(lista); // the same list: the scroll stays
    expect(lista.scrollTop).toBe(120);
    expect(aperturas()).toBe(abiertasAntes); // the open mail is not fetched again
  });

  it('shows a sent mail in the list right after Enviar', async () => {
    // Owner 15/12: "acabo de mandar un mail, llegó al destinatario y no lo veo en los enviados".
    api.post.mockResolvedValue({ data: { message_id: '<x@example.com>', copia_en_enviados: true } });
    abrir();
    await screen.findByText('Consulta de stock');
    const antes = api.get.mock.calls.filter(([url]) => url === '/mail/mensajes').length;
    fireEvent.click(screen.getByRole('button', { name: /Nuevo mail/ }));
    fireEvent.change(screen.getByLabelText('Para'), { target: { value: 'cliente@example.org' } });
    fireEvent.change(screen.getByLabelText('Asunto'), { target: { value: 'Presupuesto' } });
    fireEvent.click(screen.getByRole('button', { name: /Enviar/ }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/mail/enviar', expect.anything()));
    await waitFor(() =>
      expect(api.get.mock.calls.filter(([url]) => url === '/mail/mensajes').length).toBeGreaterThan(antes),
    );
    // The folders too, without waiting for the live channel: the first send may create Enviados.
    await waitFor(() => expect(api.get.mock.calls.filter(([url]) => url === '/mail/carpetas')).toHaveLength(2));
  });

  it('tells unread mail apart and marks it read when opened', async () => {
    let sinLeer = 1;
    api.get.mockImplementation((url) => {
      if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
      if (url === '/mail/mensajes')
        return Promise.resolve({ data: { total: 2, no_leidos: 1, mensajes: [RESUMEN, { ...RESUMEN, id: 12, asunto: 'Ya leído', leido: true }] } });
      if (url === '/mail/carpetas')
        return Promise.resolve({ data: [{ buzon_id: 1, nombre: 'INBOX', delimitador: '.', papelera: false, enviados: false, no_leidos: sinLeer }] });
      if (url === '/mail/mensajes/11') {
        sinLeer = 0;
        return Promise.resolve({ data: COMPLETO });
      }
      return Promise.reject(new Error(url));
    });
    abrir();
    const fila = (await screen.findByText('Consulta de stock')).closest('button');
    expect(fila).toHaveAttribute('data-leido', 'false');
    expect(fila).toHaveTextContent('No leído');
    expect(filaDe('Ya leído')).toHaveAttribute('data-leido', 'true');
    // The count sits on Recibidos, in the folder list.
    expect(within(screen.getByRole('navigation', { name: 'Carpetas' })).getAllByLabelText('1 sin leer')).toHaveLength(2); // Recibidos and INBOX
    fireEvent.click(fila);
    await screen.findByRole('article');
    await waitFor(() => expect(filaDe('Consulta de stock')).toHaveAttribute('data-leido', 'true'));
    expect(screen.queryByLabelText('1 sin leer')).not.toBeInTheDocument();
  });

  it('closes the link popover with Escape, leaving the mail as it was', async () => {
    abrir();
    fireEvent.click(await screen.findByText('Consulta de stock'));
    await screen.findByRole('article');
    fireEvent.click(screen.getByRole('button', { name: /Vincular/ }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('article')).toHaveTextContent('¿Tienen stock?');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('closes the open mail from the reader and the composer from its own header', async () => {
    abrir();
    fireEvent.click(await screen.findByText('Consulta de stock'));
    await screen.findByRole('article');
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar mail' }));
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(screen.getByText('Elegí un mail para leerlo')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Nuevo mail/ }));
    const redactar = screen.getByRole('form', { name: 'Redactar mail' });
    fireEvent.click(within(redactar).getByRole('button', { name: 'Cerrar' }));
    expect(screen.queryByRole('form', { name: 'Redactar mail' })).not.toBeInTheDocument();
  });

  it('shows drafts in place of the list and goes back to the mail with a folder', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/mail/carpetas') return Promise.resolve({ data: [] });
      if (url === '/mail/borradores') return Promise.resolve({ data: [] });
      if (url === '/mail/mis-buzones') return Promise.resolve({ data: [] });
      return Promise.resolve({ data: { total: 1, mensajes: [RESUMEN] } });
    });
    abrir();
    await screen.findByText('Consulta de stock');
    fireEvent.click(screen.getByRole('button', { name: 'Borradores' }));
    expect(await screen.findByRole('list', { name: 'Borradores' })).toHaveTextContent('No tenés borradores');
    expect(screen.queryByText('Consulta de stock')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Borradores' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Recibidos' }));
    expect(await screen.findByText('Consulta de stock')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Recibidos' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('opens on the unread mail when Mis pendientes sends it there', async () => {
    abrir('/mail?filtro=no_leidos');
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith('/mail/mensajes', {
        params: { carpeta: 'recibidos', no_leidos: true, offset: 0, limit: 50 },
      }),
    );
    expect(screen.getByRole('button', { name: 'Sin leer' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Sin leer' })); // off again: every mail of the folder
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/mail/mensajes', { params: { carpeta: 'recibidos', offset: 0, limit: 50 } }),
    );
  });

  it('selects mail with a checkbox, the whole page, or every mail of the filter', async () => {
    api.get.mockImplementation((url) => {
      if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
      if (url === '/mail/mensajes')
        return Promise.resolve({ data: { total: 120, no_leidos: 1, mensajes: [RESUMEN, { ...RESUMEN, id: 12, asunto: 'Otro' }] } });
      if (url === '/mail/seleccion') return Promise.resolve({ data: { ids: Array.from({ length: 120 }, (_, i) => i + 1), total: 120 } });
      return Promise.reject(new Error(url));
    });
    abrir();
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Seleccionar Consulta de stock' }));
    expect(screen.getByText('1 seleccionado')).toBeInTheDocument();
    expect(screen.queryByRole('article')).not.toBeInTheDocument(); // the checkbox does not open the mail
    fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar todos' }));
    expect(screen.getByText('2 seleccionados')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Seleccionar los 120 de este filtro' }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/mail/seleccion', { params: {} }));
    expect(await screen.findByText('120 seleccionados')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar selección' }));
    expect(screen.queryByText(/seleccionad/)).not.toBeInTheDocument();
  });
});
