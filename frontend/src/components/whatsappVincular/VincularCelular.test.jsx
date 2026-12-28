/**
 * Linking a line's phone from Pricing (owner 28/12): the notice over the WhatsApp inbox and the QR window. Mocked API;
 * the QR is an invented string. Invented lines and numbers.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import api from '../../services/api';
import AvisoVincular from './AvisoVincular';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

const linea = (e) => ({ phone_id: 2, linea: 'Línea de Carla', compartida: false, aviso: true, ultimos4: '0860', estado: 'desvinculada', puede: true, ...e });
const PASO = '/whatsapp/lineas/2/vinculacion/paso';
const URL = '/whatsapp/lineas/2/vinculacion';
const falla = (status, data) => Object.assign(new Error(String(status)), { response: { status, data } });

let lineas;
let pasos; // the answers to each POST, in order; the last one repeats
const avanzar = (ms) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.useFakeTimers();
  lineas = [linea()];
  pasos = [];
  api.get.mockReset().mockImplementation(() => Promise.resolve({ data: lineas }));
  api.delete.mockReset().mockResolvedValue({});
  api.post.mockReset().mockImplementation(() => {
    const p = pasos.length > 1 ? pasos.shift() : pasos[0];
    return p instanceof Error ? Promise.reject(p) : Promise.resolve({ data: { linea: 'Línea de Carla', ultimos4: '0860', ...p } });
  });
});
afterEach(() => vi.useRealTimers());

const montar = async () => {
  const r = render(<AvisoVincular />);
  await avanzar(0);
  return r;
};
const vincular = async () => {
  await montar();
  fireEvent.click(screen.getByRole('button', { name: 'Vincular celular' }));
  await avanzar(0);
};

describe('the notice', () => {
  it('tells the owner his phone was unlinked, and reads it again every minute', async () => {
    await montar();
    expect(screen.getByRole('alert')).toHaveTextContent('Tu celular se desvinculó de Pricing. No entran ni salen mensajes de Línea de Carla.');
    lineas = [linea({ estado: 'conectada', puede: false })];
    await avanzar(60_000);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('offers a shared line to anybody', async () => {
    lineas = [linea({ linea: 'Ventas general', compartida: true })];
    await montar();
    expect(screen.getByRole('alert')).toHaveTextContent('Se desvinculó el celular de Ventas general. No entran ni salen mensajes. Si lo tenés a mano, vinculalo vos.');
  });

  it('has no button when the line has no number, and says who loads it', async () => {
    lineas = [linea({ ultimos4: null, puede: false })];
    await montar();
    expect(screen.getByRole('alert')).toHaveTextContent('falta cargar su número: pedíselo a quien configura WhatsApp');
    expect(screen.queryByRole('button')).toBeNull();
  });

  it.each([
    ['connected', [linea({ estado: 'conectada', puede: false })]],
    ['starting', [linea({ estado: 'iniciando', puede: false })]],
    ['not known', [linea({ estado: 'sin_dato', puede: false })]],
    ["another seller's line, for whoever configures", [linea({ aviso: false })]],
    ['an answer that is no list', { lineas: [] }],
  ])('shows nothing: %s', async (_, datos) => {
    lineas = datos;
    await montar();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('says a connected line without its number receives nothing', async () => {
    lineas = [linea({ estado: 'falta_numero', puede: false, ultimos4: null })];
    await montar();
    expect(screen.getByRole('alert')).toHaveTextContent('Falta cargar el número de Línea de Carla. Hasta entonces no entran ni salen mensajes');
  });

  it('shows nothing when the state cannot be read', async () => {
    api.get.mockRejectedValue(falla(500, {}));
    await montar();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('the window', () => {
  it('shows the QR, renews it, and says when the phone is linked', async () => {
    pasos = [{ paso: 'iniciando' }, { paso: 'qr', qr: 'UNO' }, { paso: 'qr', qr: 'DOS' }, { paso: 'vinculada' }];
    await vincular();
    expect(api.post).toHaveBeenLastCalledWith(URL);
    expect(screen.getByText('Conectando con WhatsApp')).toBeInTheDocument();
    await avanzar(3000);
    expect(api.post).toHaveBeenLastCalledWith(PASO);
    const qr = () => screen.getByRole('img', { name: 'Código QR para vincular el celular' }).getAttribute('src');
    expect(qr()).toBe('data:image/png;base64,UNO');
    await avanzar(3000);
    expect(qr()).toBe('data:image/png;base64,DOS');
    await avanzar(3000);
    expect(screen.getByText('Celular vinculado')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: /Código QR/ })).toBeNull();
    await avanzar(30_000);
    expect(api.post).toHaveBeenCalledTimes(4); // it stops asking
    fireEvent.click(screen.getByRole('button', { name: 'Listo' }));
    expect(api.delete).not.toHaveBeenCalled();
  });

  it('never renews an expired QR by itself', async () => {
    pasos = [{ paso: 'qr', qr: 'UNO' }, { paso: 'vencido' }, { paso: 'iniciando' }];
    await vincular();
    await avanzar(3000);
    expect(screen.getByText('El código venció')).toBeInTheDocument();
    await avanzar(30_000);
    expect(api.post).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: 'Generar otro código' }));
    await avanzar(0);
    expect(api.post).toHaveBeenLastCalledWith(URL);
  });

  it('says which number was scanned and that its chats were not saved', async () => {
    pasos = [{ paso: 'qr', qr: 'UNO' }, { paso: 'otro_numero', escaneado4: '0907' }, { paso: 'iniciando' }];
    await vincular();
    await avanzar(3000);
    expect(screen.getByText('Ese celular tiene otro número')).toBeInTheDocument();
    expect(screen.getByText(/^Escaneaste con un número/)).toHaveTextContent('0907 y esta línea es la que termina en 0860');
    expect(screen.getByText(/no guardamos ninguno de sus chats/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Probar con otro celular' }));
    await avanzar(0);
    expect(api.post).toHaveBeenLastCalledWith(URL);
  });

  it('closing frees the line, drops a late answer and stops asking', async () => {
    pasos = [{ paso: 'qr', qr: 'UNO' }];
    await vincular();
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    await avanzar(30_000);
    expect(api.delete).toHaveBeenCalledWith(URL);
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('says who is linking the line when somebody else is', async () => {
    pasos = [falla(409, { detail: 'Beto está vinculando esta línea ahora. Probá en unos minutos.' })];
    await vincular();
    expect(screen.getByText(/Beto está vinculando/)).toBeInTheDocument();
    await avanzar(30_000);
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('keeps asking through one failed step, and gives up after three', async () => {
    const caida = falla(502, { detail: 'WhatsApp no respondió; probá de nuevo' });
    pasos = [{ paso: 'qr', qr: 'UNO' }, caida, { paso: 'qr', qr: 'DOS' }, caida, caida, caida];
    await vincular();
    await avanzar(6000);
    expect(screen.getByRole('img', { name: /Código QR/ })).toHaveAttribute('src', expect.stringContaining('DOS'));
    await avanzar(9000);
    expect(screen.getByText('WhatsApp no respondió; probá de nuevo')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Probar de nuevo' })).toBeInTheDocument();
  });

  it('gives up when WhatsApp never gets to a QR, instead of holding the line forever', async () => {
    pasos = [{ paso: 'passkey' }];
    await vincular();
    await avanzar(200_000);
    expect(screen.getByText('WhatsApp pide una clave de acceso')).toBeInTheDocument(); // still says why
    expect(api.delete).toHaveBeenCalledTimes(1);
    const pedidos = api.post.mock.calls.length;
    await avanzar(60_000);
    expect(api.post).toHaveBeenCalledTimes(pedidos);
  });

  it('stops asking when the user leaves the screen with a step on its way', async () => {
    pasos = [{ paso: 'qr', qr: 'UNO' }];
    const { unmount } = await montar();
    fireEvent.click(screen.getByRole('button', { name: 'Vincular celular' }));
    unmount();
    await avanzar(30_000);
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.delete).toHaveBeenCalledTimes(1); // the line is free for somebody else
  });

  it('says WhatsApp takes too long, and frees the line without waiting to be closed', async () => {
    pasos = [{ paso: 'iniciando' }];
    await vincular();
    await avanzar(200_000);
    expect(screen.getByText(/WhatsApp tarda demasiado/)).toBeInTheDocument();
    expect(api.delete).toHaveBeenCalledTimes(1);
  });

  it('closing with the first request on its way frees the line after it, never before', async () => {
    let responder;
    api.post.mockImplementation(() => new Promise((r) => (responder = r)));
    await vincular();
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    await avanzar(1000);
    expect(api.delete).not.toHaveBeenCalled();
    responder({ data: { paso: 'qr', qr: 'UNO' } });
    await avanzar(0);
    expect(api.delete).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('never frees a line somebody else is linking', async () => {
    pasos = [falla(409, { detail: 'Carla está vinculando esta línea ahora. Probá en unos minutos.' })];
    await vincular();
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    await avanzar(1000);
    expect(api.delete).not.toHaveBeenCalled();
  });

  it('keeps the QR out of the browser storage', async () => {
    const guardar = vi.spyOn(Storage.prototype, 'setItem');
    pasos = [{ paso: 'qr', qr: 'UNO' }];
    await vincular();
    expect(guardar).not.toHaveBeenCalled();
    guardar.mockRestore();
  });
});
