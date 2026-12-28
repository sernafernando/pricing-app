/**
 * Linking a line's phone from Pricing (owner 28/12): the notice over the WhatsApp inbox and the QR window. Mocked API;
 * the QR is an invented string. Invented lines and numbers.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import api from '../../services/api';
import AvisoVincular from './AvisoVincular';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

const linea = (e) => ({ phone_id: 2, linea: 'Línea de Carla', compartida: false, propia: true, aviso: true, ultimos4: '0860', estado: 'desvinculada', puede: true, ...e });
const PASO = '/whatsapp/lineas/2/vinculacion/paso';
const URL = '/whatsapp/lineas/2/vinculacion';
const falla = (status, data) => Object.assign(new Error(String(status)), { response: { status, data } });

let lineas;
let pasos; // the answers to each POST, in order; the last one repeats
const avanzar = (ms) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  lineas = [linea()];
  pasos = [];
  api.get.mockReset().mockImplementation(() => Promise.resolve({ data: structuredClone(lineas) }));
  api.delete.mockReset().mockResolvedValue({});
  api.post.mockReset().mockImplementation(() => {
    const p = pasos.length > 1 ? pasos.shift() : pasos[0];
    return p instanceof Error ? Promise.reject(p) : Promise.resolve({ data: { linea: 'Línea de Carla', ultimos4: '0860', ...p } });
  });
});
afterEach(() => {
  cleanup(); // before the real clock: a window left open frees its line with a timer, which would run in the next test
  vi.useRealTimers();
});

/** The open window (ModalTesla has no dialog role), or null. */
const ventana = () => document.querySelector('.modal-overlay-tesla');
const montar = async () => {
  const r = render(<AvisoVincular />);
  await avanzar(0);
  return r;
};
const vincular = async () => {
  await montar();
  fireEvent.click(screen.getByRole('button', { name: /^Vincular celular/ }));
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
    lineas = [linea({ linea: 'Ventas general', compartida: true, propia: false })];
    await montar();
    expect(screen.getByRole('alert')).toHaveTextContent('Se desvinculó el celular de Ventas general. No entran ni salen mensajes. Si lo tenés a mano, vinculalo vos.');
  });

  it('offers a line without its number like any other: nobody is asked for it', async () => {
    lineas = [linea({ linea: 'Ventas general', compartida: true, propia: false, ultimos4: null })];
    await montar();
    expect(screen.getByRole('alert')).toHaveTextContent('Se desvinculó el celular de Ventas general.');
    expect(screen.getByRole('button', { name: /^Vincular celular/ })).toBeEnabled();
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

  it('says a connected line without its number receives nothing until it is written', async () => {
    lineas = [linea({ estado: 'falta_numero', ultimos4: null })];
    await montar();
    expect(screen.getByRole('alert')).toHaveTextContent('Falta escribir el número de Línea de Carla.');
    fireEvent.click(screen.getByRole('button', { name: /^Vincular celular/ }));
    expect(screen.getByLabelText('Número del celular de Línea de Carla')).toBeInTheDocument();
  });

  it('says how to take out a phone with another number linked from elsewhere', async () => {
    lineas = [linea({ estado: 'otro_numero', puede: false })];
    await montar();
    expect(screen.getByRole('alert')).toHaveTextContent('El celular conectado a Línea de Carla tiene otro número.');
    expect(screen.getByRole('alert')).toHaveTextContent('Desvinculalo en ese celular, en Dispositivos vinculados');
    expect(screen.queryByRole('button', { name: /^Vincular/ })).toBeNull();
  });

  it('shows nothing when the state cannot be read', async () => {
    api.get.mockRejectedValue(falla(500, {}));
    await montar();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('several lines, and closing the notice', () => {
  const ana = linea({ phone_id: 3, linea: 'Línea de Ana', propia: false });
  const cerrar = (nombre) => fireEvent.click(screen.getByRole('button', { name: `Cerrar el aviso de ${nombre}` }));

  it('one notice with a row per line, each linked in any order', async () => {
    lineas = [linea({ propia: false }), ana];
    pasos = [{ paso: 'vinculada' }];
    await montar();
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByRole('alert')).toHaveTextContent('Se desvinculó el celular de Línea de Ana.');
    fireEvent.click(screen.getByRole('button', { name: 'Vincular celular: Línea de Ana' }));
    await avanzar(0);
    expect(api.post).toHaveBeenLastCalledWith('/whatsapp/lineas/3/vinculacion');
  });

  it('closed, it stays closed for that line only, also after loading the page again', async () => {
    lineas = [linea(), ana];
    const { unmount } = await montar();
    cerrar('Línea de Carla');
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    unmount();
    await montar();
    expect(screen.getByRole('listitem')).toHaveTextContent('Línea de Ana');
    cerrar('Línea de Ana');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('closed, it comes back when what has to be done changes', async () => {
    lineas = [linea({ estado: 'otro_numero', puede: true })];
    await montar();
    fireEvent.click(screen.getByRole('button', { name: /^Cerrar el aviso/ }));
    expect(screen.queryByRole('alert')).toBeNull();
    lineas = [linea({ estado: 'otro_numero', puede: false })];
    await avanzar(60_000);
    expect(screen.getByRole('alert')).toHaveTextContent('Desvinculalo en ese celular');
  });

  it('without storage, closing a second one keeps the first closed', async () => {
    const guardar = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full');
    });
    lineas = [linea(), ana];
    await montar();
    cerrar('Línea de Carla');
    cerrar('Línea de Ana');
    expect(screen.queryByRole('alert')).toBeNull();
    guardar.mockRestore();
  });

  it('comes back when the line is linked and drops again', async () => {
    await montar();
    cerrar('Línea de Carla');
    lineas = [linea({ estado: 'iniciando', puede: false })];
    await avanzar(60_000);
    lineas = [linea()];
    await avanzar(60_000);
    expect(screen.queryByRole('alert')).toBeNull(); // it was never linked
    lineas = [linea({ estado: 'conectada', puede: false })];
    await avanzar(60_000);
    lineas = [linea()];
    await avanzar(60_000);
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('comes back after a day, and when it has something else to say', async () => {
    await montar();
    cerrar('Línea de Carla');
    await avanzar(23 * 3_600_000);
    expect(screen.queryByRole('alert')).toBeNull();
    await avanzar(3_600_000);
    expect(screen.getByRole('alert')).toBeInTheDocument();
    cerrar('Línea de Carla');
    lineas = [linea({ estado: 'falta_numero' })];
    await avanzar(60_000);
    expect(screen.getByRole('alert')).toHaveTextContent('Falta escribir el número');
  });
});

describe('the window', () => {
  it.each([
    ['iniciando', { paso: 'iniciando' }, true],
    ['qr', { paso: 'qr', qr: 'UNO' }, true],
    ['passkey', { paso: 'passkey' }, true],
    ['otro_numero', { paso: 'otro_numero', escaneado4: '0907' }, false],
    ['vencido', { paso: 'vencido' }, false],
    ['vinculada', { paso: 'vinculada' }, false],
    ['error', falla(502, {}), true],
  ])('closes with X and with Esc while: %s', async (_, dato, conTurno) => {
    for (const cerrar of [() => fireEvent.click(screen.getByRole('button', { name: 'Cerrar modal' })), () => fireEvent.keyDown(document, { key: 'Escape' })]) {
      api.delete.mockClear();
      pasos = [dato];
      await vincular();
      expect(ventana()).not.toBeNull();
      cerrar();
      await avanzar(0);
      expect(ventana()).toBeNull();
      expect(api.delete).toHaveBeenCalledTimes(conTurno ? 1 : 0); // the turn, when it is still held
      cleanup();
    }
  });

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

  describe('a line without its number', () => {
    const escribir = async (valor) => {
      fireEvent.change(screen.getByLabelText('Número del celular de Línea de Carla'), { target: { value: valor } });
      fireEvent.click(screen.getByRole('button', { name: 'Seguir' }));
      await avanzar(0);
    };
    beforeEach(() => {
      lineas = [linea({ ultimos4: null })];
    });

    it('asks for it before any code, and sends it once', async () => {
      pasos = [{ paso: 'iniciando', ultimos4: '0733' }, { paso: 'qr', qr: 'UNO', ultimos4: '0733' }];
      await vincular();
      expect(api.post).not.toHaveBeenCalled();
      expect(screen.getByRole('button', { name: 'Seguir' })).toBeDisabled();
      await escribir(' 11 0000-0733 ');
      expect(api.post).toHaveBeenLastCalledWith(URL, { numero: '11 0000-0733' });
      expect(screen.getByText(/termina en 0733$/)).toBeInTheDocument();
      await avanzar(3000);
      expect(api.post).toHaveBeenLastCalledWith(PASO);
      expect(screen.getByRole('img', { name: /Código QR/ })).toBeInTheDocument();
    });

    it.each([
      [409, { codigo: 'numero_existente', detail: 'Ese número ya es el de Ventas general: no puede estar en dos líneas' }],
      [422, { detail: 'Escribí el número con su característica' }],
    ])('keeps what was written to correct it when refused (%i)', async (status, data) => {
      pasos = [falla(status, data), { paso: 'iniciando', ultimos4: '0733' }];
      await vincular();
      await escribir('11 0000-0860');
      expect(within(ventana()).getByRole('alert')).toHaveTextContent(data.detail);
      expect(screen.getByLabelText('Número del celular de Línea de Carla')).toHaveValue('11 0000-0860');
      expect(api.delete).not.toHaveBeenCalled();
      await escribir('11 0000-0733');
      expect(screen.getByText('Conectando con WhatsApp')).toBeInTheDocument();
    });

    it('goes on with the number written meanwhile by who configures', async () => {
      pasos = [falla(409, { codigo: 'numero_escrito', detail: 'Esta línea ya tiene su número' }), { paso: 'iniciando', ultimos4: '0861' }];
      await vincular();
      await escribir('11 0000-0733');
      expect(screen.getByText('Esta línea ya tiene su número')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Probar de nuevo' }));
      await avanzar(0);
      expect(api.post).toHaveBeenLastCalledWith(URL);
    });

    it('closes without having asked for anything', async () => {
      await vincular();
      fireEvent.keyDown(document, { key: 'Escape' });
      await avanzar(0);
      expect(ventana()).toBeNull();
      expect(api.post).not.toHaveBeenCalled();
      expect(api.delete).not.toHaveBeenCalled();
    });
  });

  it('closing frees the line, drops a late answer and stops asking', async () => {
    pasos = [{ paso: 'qr', qr: 'UNO' }];
    await vincular();
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    await avanzar(30_000);
    expect(api.delete).toHaveBeenCalledWith(URL);
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(ventana()).toBeNull();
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
    fireEvent.click(screen.getByRole('button', { name: /^Vincular celular/ }));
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
