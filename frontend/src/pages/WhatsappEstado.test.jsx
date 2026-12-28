/**
 * "Estado de WhatsApp" (whatsapp.config): each line's health, so the owner can confirm the WAHA webhook after deploying
 * it. It reads and links an unlinked phone; it only reads `GET /whatsapp/estado`. Invented sessions.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import WhatsappEstado from './WhatsappEstado';
import { textoSondeo, textoWaha } from '../utils/whatsappEstado';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }));

const LINEAS = [
  {
    phone_id: 1,
    linea: 'General',
    sesion: 'Ventas_Prueba',
    activa: true,
    vendedor: null,
    waha: { estado: 'WORKING', error: null },
    sondeo: 'webhook',
    webhook_reciente: true,
    ultimo_sondeo: '2026-12-09T17:40:00Z',
    ultimo_mensaje: '2026-12-09T17:53:00Z',
  },
  {
    phone_id: 2,
    linea: 'Vendedor',
    sesion: 'Vendedor_Prueba',
    activa: true,
    vendedor: 'VENDEDOR PRUEBA',
    waha: { estado: null, error: 'WAHA no respondió' },
    sondeo: 'cada_5_min',
    webhook_reciente: false,
    ultimo_sondeo: '2026-12-09T17:57:00Z',
    ultimo_mensaje: null,
  },
  {
    phone_id: 3,
    linea: 'Vieja',
    sesion: 'Vieja_Prueba',
    activa: false,
    vendedor: null,
    waha: { estado: 'SCAN_QR_CODE', error: null },
    sondeo: 'apagada',
    webhook_reciente: false,
    ultimo_sondeo: null,
    ultimo_mensaje: null,
  },
];

// A line's row, found by its row header (the line's name, then its WAHA session).
const fila = (nombre) => screen.getByRole('rowheader', { name: new RegExp(`^${nombre}`) }).closest('tr');

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: { lineas: LINEAS } });
});

describe('WhatsappEstado', () => {
  it('reads only the lines status, never writes', async () => {
    render(<WhatsappEstado />);
    await screen.findByRole('table', { name: 'Estado de las líneas de WhatsApp' });

    expect(api.get).toHaveBeenCalledWith('/whatsapp/estado');
    for (const escribir of [api.post, api.put, api.patch, api.delete]) expect(escribir).not.toHaveBeenCalled();
  });

  it('shows each line: active, vendedor, WAHA, how it is polled, whether the webhook is alive, its last poll and message', async () => {
    render(<WhatsappEstado />);
    await screen.findByRole('table', { name: 'Estado de las líneas de WhatsApp' });

    const general = within(fila('General'));
    expect(general.getByText('Activa')).toBeInTheDocument();
    expect(general.getByText('Línea compartida')).toBeInTheDocument();
    expect(general.getByText('Conectada')).toBeInTheDocument();
    expect(general.getByText('Webhook: lee cada 30 min')).toBeInTheDocument();
    expect(general.getByText('Llegó en los últimos 30 min')).toBeInTheDocument(); // the webhook: never its time
    expect(general.getByText('09/12 14:40')).toBeInTheDocument(); // last poll
    expect(general.getByText('09/12 14:53')).toBeInTheDocument(); // last message

    const vendedor = within(fila('Vendedor'));
    expect(vendedor.getByText('VENDEDOR PRUEBA')).toBeInTheDocument();
    expect(vendedor.getByText('WAHA no respondió')).toBeInTheDocument();
    expect(vendedor.getByText('Sin webhook: lee cada 5 min')).toBeInTheDocument();
    expect(vendedor.getByText('Nada en los últimos 30 min')).toBeInTheDocument();
    expect(vendedor.getAllByText('Nunca')).toHaveLength(1); // no message yet

    const vieja = within(fila('Vieja'));
    expect(vieja.getByText('Apagada', { selector: '[data-activa]' })).toBeInTheDocument();
    expect(vieja.getByText('Falta escanear el QR')).toBeInTheDocument();
    expect(vieja.getByText('No se lee')).toBeInTheDocument();
  });

  it('Actualizar reads the status again', async () => {
    const user = userEvent.setup();
    render(<WhatsappEstado />);
    await screen.findByRole('table', { name: 'Estado de las líneas de WhatsApp' });

    await user.click(screen.getByRole('button', { name: 'Actualizar' }));

    expect(api.get.mock.calls.filter(([url]) => url === '/whatsapp/estado')).toHaveLength(2);
  });

  it('says so when the status cannot be read, and when there are no lines', async () => {
    api.get.mockRejectedValue(Object.assign(new Error('x'), { response: { status: 503 } }));
    const { unmount } = render(<WhatsappEstado />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo leer el estado de WhatsApp.');
    unmount();

    api.get.mockResolvedValue({ data: { lineas: [] } });
    render(<WhatsappEstado />);
    expect(await screen.findByText('No hay líneas de WhatsApp cargadas.')).toBeInTheDocument();
  });

  it('says the connected phone is another one also when it can be linked, and when the links cannot be read', async () => {
    const vinculables = [{ phone_id: LINEAS[0].phone_id, linea: LINEAS[0].linea, ultimos4: '0860', estado: 'otro_numero', puede: true }];
    api.get.mockImplementation((url) => Promise.resolve({ data: url === '/whatsapp/vinculacion' ? vinculables : { lineas: LINEAS } }));
    const { unmount } = render(<WhatsappEstado />);
    expect(await screen.findByText('El celular conectado tiene otro número')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Vincular celular de/ })).toBeInTheDocument();
    unmount();
    api.get.mockImplementation((url) => (url === '/whatsapp/vinculacion' ? Promise.reject(new Error('x')) : Promise.resolve({ data: { lineas: LINEAS } })));
    render(<WhatsappEstado />);
    expect(await screen.findByText(/No se pudo leer si hay celulares para vincular/)).toBeInTheDocument();
  });

  it('names every WAHA status and polling mode in Spanish', () => {
    expect(['WORKING', 'STARTING', 'STOPPED', 'SCAN_QR_CODE', 'FAILED', 'OTRO'].map((e) => textoWaha({ estado: e }))).toEqual([
      'Conectada',
      'Iniciando',
      'Detenida',
      'Falta escanear el QR',
      'Con error',
      'OTRO',
    ]);
    expect(textoWaha({ estado: null, error: null })).toBe('Sin dato');
    expect(['webhook', 'cada_5_min', 'apagada'].map(textoSondeo)).toEqual([
      'Webhook: lee cada 30 min',
      'Sin webhook: lee cada 5 min',
      'No se lee',
    ]);
  });

  it('links an unlinked phone from its row, with its number loaded or not', async () => {
    const v = (e) => ({ compartida: true, aviso: true, ultimos4: '0860', puede: false, ...e });
    const vinculables = [
      v({ phone_id: 1, linea: 'General', estado: 'desvinculada', puede: true }),
      v({ phone_id: 2, linea: 'Vendedor', estado: 'desvinculada', ultimos4: null, puede: true }),
    ];
    api.get.mockImplementation((url) => Promise.resolve({ data: url === '/whatsapp/vinculacion' ? vinculables : { lineas: LINEAS } }));
    api.post.mockResolvedValue({ data: { paso: 'vinculada', linea: 'General', ultimos4: '0860' } });
    render(<WhatsappEstado />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular celular de General' }));
    expect(await screen.findByText('Celular vinculado')).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/whatsapp/lineas/1/vinculacion');
    expect(within(fila('Vendedor')).getByRole('button', { name: 'Vincular celular de Vendedor' })).toBeInTheDocument();
    expect(screen.queryByText(/Falta cargar/)).toBeNull();
  });

  it('says, on its row, what is wrong with the phone connected', async () => {
    const v = (e) => ({ compartida: true, aviso: true, ultimos4: null, ...e });
    const vinculables = [
      v({ phone_id: 1, linea: 'General', estado: 'falta_numero', puede: true }),
      v({ phone_id: 2, linea: 'Vendedor', estado: 'otro_numero', ultimos4: '0861', puede: false }),
    ];
    api.get.mockImplementation((url) => Promise.resolve({ data: url === '/whatsapp/vinculacion' ? vinculables : { lineas: LINEAS } }));
    render(<WhatsappEstado />);
    await userEvent.click(await screen.findByRole('button', { name: 'Vincular celular de General' }));
    expect(screen.getByLabelText('Número del celular de General')).toBeInTheDocument();
    expect(within(fila('General')).getByText(/falta escribir el número de la línea/)).toBeInTheDocument();
    expect(within(fila('Vendedor')).getByText(/tiene otro número\. Desvinculalo en ese celular/)).toBeInTheDocument();
  });
});
