/**
 * "Números para vincular" (WAHA stage 1 PR3, linker B; owner L13, L15, L17-L19): the WhatsApp chat numbers not linked
 * yet, one tab per state with its count. For each number the customer is searched by any field (DNI, CUIT, name,
 * address, code) and linked with a click; it can also be marked prospect, discarded or sent back to pending. The
 * Internos tab lists our own numbers and the "¿interno?" suggestions; with `whatsapp.config` the internal list is
 * edited there. Layout as artboard 03 (waha-bandeja-plan A): header with the search on the right, underline tabs with a
 * count badge, a toast with Deshacer after linking, Línea/Estado columns, ghost secondary actions, a two-column linker
 * with the match highlighted, a footer with the range, and the Internos tab split. Invented numbers and names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import WhatsappNumeros from './WhatsappNumeros';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const CONTEOS = { pendiente: 2, prospecto: 1, no_cliente: 1, interno: 1 };
const fila = (extra) => ({
  telefono_whatsapp: 'Ventas',
  estado: 'pendiente',
  volvio_a_escribir: false,
  nota: null,
  ultimo_mensaje: '2026-12-03T12:00:00Z',
  interno: null,
  sugerido_interno: false,
  ...extra,
});
const PENDIENTES = [
  fila({ chat_id: 1, telefono: '5491100000001', nombre: 'José Pérez' }),
  fila({ chat_id: 2, telefono: '5491100000002', nombre: 'Volvió', volvio_a_escribir: true }),
];
const INTERNOS_TAB = [
  fila({ chat_id: 7, telefono: '5491100000007', nombre: 'Depósito', estado: 'interno', interno: 'Depósito' }),
  fila({ chat_id: 8, telefono: '5491100000008', nombre: 'Juan de Gauss', sugerido_interno: true }),
];
const LISTA_INTERNOS = [{ id: 3, telefono: '1100000007', etiqueta: 'Depósito' }];
const SUGERIDOS = [{ cust_id: 310, cust_name: 'GOMEZ ANA', cust_taxnumber: '20-12345678-6', cust_address: null, cust_city: 'Moron', por: [{ dato: 'TELEFONO', valor: '1100000001' }, { dato: 'CUIT', valor: '20123456786' }] }, { cust_id: 320, cust_name: 'GOMEZ LUIS', cust_taxnumber: null, cust_address: null, cust_city: null, por: [{ dato: 'DNI', valor: '30111222' }] }];
const CLIENTES = [{ cust_id: 202, cust_name: 'PEREZ JUAN', cust_taxnumber: '23.456.789', cust_address: 'Calle Falsa 123', cust_city: 'Rosario' }];

function respuestas({ items = PENDIENTES, sugeridos = [] } = {}) {
  api.get.mockImplementation((url, config) => {
    if (url === '/whatsapp/numeros-para-vincular') {
      const { estado } = config.params;
      const datos = estado === 'interno' ? INTERNOS_TAB : items.map((n) => ({ ...n, estado, volvio_a_escribir: estado === 'pendiente' && n.volvio_a_escribir }));
      return Promise.resolve({ data: { items: datos, total: datos.length, conteos: CONTEOS } });
    }
    if (url === '/whatsapp/internos') return Promise.resolve({ data: LISTA_INTERNOS });
    if (url === '/whatsapp/chats/1/suggested-customers') return sugeridos instanceof Error ? Promise.reject(sugeridos) : Promise.resolve({ data: sugeridos });
    if (url === '/whatsapp/clientes') return Promise.resolve({ data: CLIENTES });
    return Promise.reject(new Error(url));
  });
}

beforeEach(() => {
  perms.granted = ['whatsapp.vincular'];
  for (const fn of [api.get, api.post, api.put, api.patch, api.delete]) fn.mockReset();
  respuestas();
});

const filas = () => within(screen.getByRole('table', { name: 'Números' })).getAllByRole('row').slice(1);

describe('WhatsappNumeros', () => {
  it('shows one tab per state with its count, pending first, and marks the ones that wrote again', async () => {
    render(<WhatsappNumeros />);
    expect(await screen.findByText('+5491100000001')).toBeInTheDocument();
    const tabs = screen.getAllByRole('tab').map((t) => t.textContent);
    expect(tabs).toEqual(['Pendientes2', 'Prospectos1', 'Descartados1', 'Internos1']);
    expect(api.get).toHaveBeenCalledWith('/whatsapp/numeros-para-vincular', {
      params: { estado: 'pendiente', q: undefined, limit: 50, offset: 0 },
    });
    expect(within(filas()[1]).getByText('Volvió a escribir')).toBeInTheDocument();
  });

  it('finds the customer by any field through the WhatsApp search (never /clientes) and links the number', async () => {
    api.post.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' }), 'falsa 123');
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith('/whatsapp/clientes', { params: { q: 'falsa 123', limit: 10 } }),
    );
    expect(api.get.mock.calls.some(([url]) => url === '/clientes')).toBe(false);
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir 202 PEREZ JUAN' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 202 });
    expect(await screen.findByRole('status')).toHaveTextContent('+5491100000001 vinculado a 202 PEREZ JUAN');
  });

  it('suggests above the search every customer that matches, says by which data, and links only the one picked', async () => {
    respuestas({ sugeridos: SUGERIDOS });
    api.post.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    const sugeridos = await screen.findByRole('region', { name: 'Puede ser uno de estos 2 clientes' });
    const [ana, luis] = within(sugeridos).getAllByRole('listitem');
    expect(ana).toHaveTextContent('310 GOMEZ ANA');
    expect(ana).toHaveTextContent('Coincide por teléfono 1100000001 y CUIT 20123456786');
    expect(luis).toHaveTextContent('Coincide por DNI 30111222');
    const buscador = screen.getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' });
    expect(sugeridos.compareDocumentPosition(buscador)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(api.post).not.toHaveBeenCalled();
    await userEvent.click(within(luis).getByRole('button', { name: 'Elegir 320 GOMEZ LUIS, sugerido' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 320 });
    expect(await screen.findByRole('status')).toHaveTextContent('+5491100000001 vinculado a 320 GOMEZ LUIS');
  });

  it('shows no suggestions without a match, and says so when they could not be read', async () => {
    const { unmount } = render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/1/suggested-customers'));
    expect(screen.queryByText(/Puede ser|No se pudo ver/)).toBeNull();
    unmount();
    respuestas({ sugeridos: new Error('500') });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    expect(await screen.findByText(/No se pudo ver si ya hay clientes que coincidan/)).toBeInTheDocument();
  });

  it('shows the last message time in Buenos Aires whatever the browser zone', async () => {
    vi.stubEnv('TZ', 'UTC');
    try {
      render(<WhatsappNumeros />);
      const tabla = await screen.findByRole('table', { name: 'Números' });
      expect((await within(tabla).findAllByText(/^3\/12\/26, 9:00/)).length).toBeGreaterThan(0);
      expect(within(tabla).queryByText(/12:00/)).toBeNull();
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it('marks a prospect, discards and sends back to pending', async () => {
    api.put.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Prospecto +5491100000001' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/estado', { estado: 'prospecto' });
    await userEvent.click(screen.getByRole('button', { name: 'Descartar +5491100000002' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/2/estado', { estado: 'no_cliente' });
    await userEvent.click(screen.getByRole('tab', { name: /Descartados/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'A pendientes +5491100000001' }));
    expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/estado', { estado: 'pendiente' });
  });

  it('says why an action failed', async () => {
    api.put.mockRejectedValue({ response: { data: { error: { message: 'Otro usuario acaba de cambiar este chat: recargá la vista' } } } });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Descartar +5491100000001' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Otro usuario acaba de cambiar este chat');
  });

  it('lists internal numbers and suggestions; marking and editing need whatsapp.config', async () => {
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('tab', { name: /Internos/ }));
    expect(await screen.findByText('+5491100000008')).toBeInTheDocument();
    expect(screen.getByText('¿Interno?')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Marcar como interno/ })).toBeNull();
    expect(screen.queryByRole('table', { name: 'Lista de números internos' })).toBeNull();
  });

  it('with whatsapp.config: marks a suggestion internal and edits the internal list', async () => {
    perms.granted = ['whatsapp.vincular', 'whatsapp.config'];
    api.post.mockResolvedValue({ data: {} });
    api.patch.mockResolvedValue({ data: {} });
    api.delete.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('tab', { name: /Internos/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'Marcar como interno +5491100000008' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/8/interno', {});

    const lista = await screen.findByRole('table', { name: 'Lista de números internos' });
    expect(within(lista).getByText('1100000007')).toBeInTheDocument();
    const etiqueta = within(lista).getByRole('textbox', { name: 'Etiqueta de 1100000007' });
    await userEvent.clear(etiqueta);
    await userEvent.type(etiqueta, 'Depósito central');
    await userEvent.click(within(lista).getByRole('button', { name: 'Guardar 1100000007' }));
    expect(api.patch).toHaveBeenCalledWith('/whatsapp/internos/3', { etiqueta: 'Depósito central' });
    await userEvent.click(within(lista).getByRole('button', { name: 'Quitar 1100000007' }));
    expect(api.delete).toHaveBeenCalledWith('/whatsapp/internos/3');

    await userEvent.type(screen.getByRole('textbox', { name: 'Teléfono interno' }), '11 0000-0009');
    await userEvent.type(screen.getByRole('textbox', { name: 'Etiqueta' }), 'Soporte');
    await userEvent.click(screen.getByRole('button', { name: 'Agregar interno' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/internos', { telefono: '11 0000-0009', etiqueta: 'Soporte' });
  });

  it('clears a load error once a later load works', async () => {
    api.get.mockRejectedValueOnce({ response: { data: { error: { message: 'Falló la carga' } } } });
    render(<WhatsappNumeros />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Falló la carga');
    await userEvent.click(screen.getByRole('tab', { name: /Prospectos/ }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  });

  it('with whatsapp.config alone: the Internos tab, to mark and edit internal numbers, and Líneas', async () => {
    perms.granted = ['whatsapp.config'];
    render(<WhatsappNumeros />);
    expect(await screen.findByText('+5491100000008')).toBeInTheDocument();
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['Internos1', 'Líneas']);
    expect(api.get).toHaveBeenCalledWith('/whatsapp/numeros-para-vincular', {
      params: { estado: 'interno', q: undefined, limit: 50, offset: 0 },
    });
    expect(screen.getByRole('button', { name: 'Marcar como interno +5491100000008' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Vincular|^Prospecto|^Descartar/ })).toBeNull();
    expect(await screen.findByRole('table', { name: 'Lista de números internos' })).toBeInTheDocument();
  });
});

describe('WhatsappNumeros, artboard 03', () => {
  it('moves between tabs with the arrow keys', async () => {
    render(<WhatsappNumeros />);
    const pendientes = await screen.findByRole('tab', { name: /Pendientes/ });
    pendientes.focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: /Prospectos/ })).toHaveAttribute('aria-selected', 'true');
    await userEvent.keyboard('{ArrowLeft}{ArrowLeft}');
    expect(screen.getByRole('tab', { name: /Internos/ })).toHaveAttribute('aria-selected', 'true');
  });

  it('shows Línea and an Estado chip; a chat without a WhatsApp name says so', async () => {
    respuestas({ items: [...PENDIENTES, fila({ chat_id: 5, telefono: '5493510000005', nombre: null })] });
    render(<WhatsappNumeros />);
    const tabla = await screen.findByRole('table', { name: 'Números' });
    const titulos = within(tabla).getAllByRole('columnheader').map((th) => th.textContent);
    expect(titulos).toEqual(['Número', 'Nombre en WhatsApp', 'Línea', 'Último mensaje', 'Estado', 'Acciones']);
    expect(within(filas()[1]).getByText('Volvió a escribir')).toHaveAttribute('class', expect.stringContaining('chip'));
    expect(within(filas()[2]).getByText('Sin nombre')).toBeInTheDocument();
    expect(within(filas()[2]).getByText('No guardó nombre en WhatsApp')).toBeInTheDocument();
    expect(within(filas()[2]).queryByText('—')).toBeNull();
  });

  it('a number that wrote to several lines is one row: its latest line and how many more', async () => {
    respuestas({ items: [fila({ chat_id: 1, telefono: '5491100000001', nombre: 'José Pérez', telefono_whatsapp: 'Ventas Agus', lineas: 3 }), fila({ chat_id: 2, telefono: '5491100000002', nombre: 'Ana', lineas: 2 }), fila({ chat_id: 3, telefono: '5491100000003', nombre: 'Uno', lineas: 1 })] });
    render(<WhatsappNumeros />);
    await screen.findByRole('table', { name: 'Números' });
    expect(within(filas()[0]).getByText('Ventas Agus +2 líneas')).toBeInTheDocument();
    expect(within(filas()[1]).getByText('Ventas +1 línea')).toBeInTheDocument();
    expect(within(filas()[2]).getByText('Ventas')).toBeInTheDocument();
  });

  it('Vincular is the primary action of the open row; Prospecto and Descartar are ghost buttons', async () => {
    render(<WhatsappNumeros />);
    const vincular = await screen.findByRole('button', { name: 'Vincular +5491100000001' });
    expect(screen.getByRole('button', { name: 'Prospecto +5491100000001' })).toHaveClass('ghost');
    expect(screen.getByRole('button', { name: 'Descartar +5491100000001' })).toHaveClass('ghost');
    expect(screen.getByRole('button', { name: 'Descartar +5491100000001' })).not.toHaveClass('outline-subtle-danger');
    expect(vincular).not.toHaveClass('primary');
    await userEvent.click(vincular);
    expect(vincular).toHaveClass('primary');
    expect(vincular).toHaveAttribute('aria-expanded', 'true');
  });

  it('the Descartados tab offers Vincular', async () => {
    api.post.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('tab', { name: /Descartados/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' }), 'perez');
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir 202 PEREZ JUAN' }));
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/1/vincular', { cust_id: 202 });
  });

  it('the linker counts the customers found, says the limit and highlights what matched', async () => {
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    expect(screen.getByText(/Mismo buscador que Clientes/)).toBeInTheDocument();
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' }), 'falsa 1');
    expect(await screen.findByText('1 cliente encontrado')).toBeInTheDocument();
    expect(screen.getByText('máx. 10')).toBeInTheDocument();
    const lista = screen.getByRole('list', { name: 'Clientes encontrados' });
    expect([...lista.querySelectorAll('mark')].map((m) => m.textContent)).toEqual(['Falsa 1']);
  });

  it('after linking, the toast offers Deshacer: one server call unlinks, removes the phone it added and puts every chat back', async () => {
    respuestas({ items: [{ ...PENDIENTES[0], nota: 'pidió precio' }] });
    api.post.mockResolvedValue({ data: {} });
    api.delete.mockResolvedValue({ data: {} });
    api.put.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('tab', { name: /Prospectos/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' }), 'perez');
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir 202 PEREZ JUAN' }));
    const aviso = await screen.findByRole('status');
    expect(aviso).toHaveTextContent('+5491100000001 vinculado a 202 PEREZ JUAN. El número quedó guardado como teléfono del cliente.');
    await userEvent.click(within(aviso).getByRole('button', { name: 'Deshacer' }));
    expect(api.delete).toHaveBeenCalledWith('/whatsapp/chats/1/vinculo', { params: { quitar_contacto: true } });
    // The server puts each chat back in its own state with its note: nothing else is sent.
    expect(await screen.findByRole('status')).toHaveTextContent('+5491100000001 ya no está vinculado');
    expect(api.put).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Cerrar aviso' }));
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('undoing a link from Pendientes only unlinks', async () => {
    api.post.mockResolvedValue({ data: {} });
    api.delete.mockResolvedValue({ data: {} });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' }), 'perez');
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir 202 PEREZ JUAN' }));
    await userEvent.click(within(await screen.findByRole('status')).getByRole('button', { name: 'Deshacer' }));
    await waitFor(() =>
      expect(api.delete).toHaveBeenCalledWith('/whatsapp/chats/1/vinculo', { params: { quitar_contacto: true } }),
    );
    expect(api.put).not.toHaveBeenCalled();
  });

  it('a failed Deshacer says why', async () => {
    api.post.mockResolvedValue({ data: {} });
    api.delete.mockRejectedValue({ response: { data: { error: { message: 'Falló la red' } } } });
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('tab', { name: /Descartados/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular +5491100000001' }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar cliente por DNI, CUIT, nombre, dirección o código' }), 'perez');
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir 202 PEREZ JUAN' }));
    await userEvent.click(within(await screen.findByRole('status')).getByRole('button', { name: 'Deshacer' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Falló la red');
    expect(api.put).not.toHaveBeenCalled();
  });

  it('the footer always says the range, newest first; Prospectos and Descartados explain themselves', async () => {
    render(<WhatsappNumeros />);
    expect(await screen.findByText('1–2 de 2 · los más recientes primero')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Anteriores' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Siguientes' })).toBeDisabled();
    await userEvent.click(screen.getByRole('tab', { name: /Prospectos/ }));
    expect(await screen.findByText(/Prospectos: todavía no compran/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: /Descartados/ }));
    expect(await screen.findByText(/Si un descartado vuelve a escribir/)).toBeInTheDocument();
  });

  it('Internos: the chats beside the list editor, with the phone format hint', async () => {
    perms.granted = ['whatsapp.vincular', 'whatsapp.config'];
    render(<WhatsappNumeros />);
    await userEvent.click(await screen.findByRole('tab', { name: /Internos/ }));
    const chats = await screen.findByRole('region', { name: 'Chats internos y sugeridos' });
    expect(within(chats).getByRole('table', { name: 'Chats internos' })).toBeInTheDocument();
    expect(within(chats).getByText('Depósito', { selector: '[class*="chip"]' })).toBeInTheDocument();
    const lista = await screen.findByRole('region', { name: 'Lista de números internos' });
    expect(within(lista).getByText(/11 2345-6789 o \+54 9 11 2345-6789/)).toBeInTheDocument();
  });
});
