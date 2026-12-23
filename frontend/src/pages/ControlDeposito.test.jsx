import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import ControlDeposito from './ControlDeposito';
import api from '../services/api';

/**
 * Control Depósito against the real contract of `rma_control_deposito.py` / `ControlDepositoService`:
 * the scan body is `{codigo, operador_id}`, its answer `{requires_operador, item, action, message}` (errors are
 * HTTP errors), and the PIN is checked by `/config-operaciones/operadores/validar-pin` (`{ok, operador_id, nombre}`).
 */

const SCAN = '/rma-control-deposito/scan';
const PIN = '/config-operaciones/operadores/validar-pin';

const ITEM = {
  id: 5,
  rma_caso_item_id: 50,
  caso_id: 9,
  numero_caso: 'RMA-0009',
  serial_number: 'SN-123',
  ean: '7790000000001',
  item_id: 1,
  producto_desc: 'Router Inventado',
  estado: 'rma',
  pistoleado_rma_por: 1,
  pistoleado_rma_fecha: '2026-12-20T13:00:00+00:00',
  pistoleado_depo_por: 1,
  pistoleado_depo_operador_id: 7,
  pistoleado_depo_fecha: '2026-12-21T13:00:00+00:00',
  created_at: '2026-12-20T12:00:00+00:00',
};

const NECESITA_PIN = {
  requires_operador: true,
  item: ITEM,
  message: 'Item requiere escaneo de depósito con PIN de operador',
};
const EN_DEPOSITO = {
  requires_operador: false,
  item: { ...ITEM, estado: 'deposito' },
  action: 'deposito_scan',
  message: 'Item escaneado → deposito',
};

const scans = () => api.post.mock.calls.filter(([url]) => url === SCAN).map(([, body]) => body);

const escanear = (codigo) => {
  const input = screen.getByPlaceholderText('Escanear serie o EAN...');
  fireEvent.change(input, { target: { value: codigo } });
  fireEvent.keyDown(input, { key: 'Enter' });
};

const ingresarPin = async (pin) => {
  fireEvent.change(await screen.findByPlaceholderText('••••'), { target: { value: pin } });
  fireEvent.click(screen.getByRole('button', { name: 'Confirmar' }));
};

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  api.get.mockImplementation((url) =>
    Promise.resolve({
      data: url.includes('/stats')
        ? { pendiente: 0, rma: 1, deposito: 0, no_baja: 0, total: 1 }
        : { items: [ITEM], total: 1, page: 1, page_size: 50, total_pages: 1 },
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
});

describe('ControlDeposito', () => {
  it('sends the scanned code as `codigo` and shows the answer as a success', async () => {
    api.post.mockResolvedValue({
      data: { requires_operador: false, item: ITEM, action: 'rma_scan', message: 'Item escaneado → rma' },
    });
    render(<ControlDeposito />);
    await screen.findByText('Router Inventado');
    const cargas = api.get.mock.calls.length;

    escanear('SN-123');

    const aviso = await screen.findByText('Item escaneado → rma');
    expect(aviso.className).toMatch(/feedbackSuccess/);
    expect(scans()).toEqual([{ codigo: 'SN-123' }]);
    await waitFor(() => expect(api.get.mock.calls.length).toBeGreaterThan(cargas));
  });

  it('validates the PIN on the operators route and finishes the scan with that operator', async () => {
    api.post.mockImplementation((url, body) => {
      if (url === PIN) return Promise.resolve({ data: { ok: true, operador_id: 7, nombre: 'Operador' } });
      return Promise.resolve({ data: body.operador_id ? EN_DEPOSITO : NECESITA_PIN });
    });
    render(<ControlDeposito />);

    escanear('SN-123');
    await ingresarPin('1234');

    expect(await screen.findByText('Item escaneado → deposito')).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith(PIN, { pin: '1234' });
    expect(scans()).toEqual([{ codigo: 'SN-123' }, { codigo: 'SN-123', item_id: 5, operador_id: 7 }]);
    expect(screen.queryByText('Operador requerido')).not.toBeInTheDocument();
  });

  it('keeps the scanned item after a wrong PIN, so the second try finishes it', async () => {
    api.post.mockImplementation((url, body) => {
      if (url === PIN) {
        return Promise.resolve({ data: body.pin === '1234' ? { ok: true, operador_id: 7 } : { ok: false } });
      }
      return Promise.resolve({ data: body.operador_id ? EN_DEPOSITO : NECESITA_PIN });
    });
    render(<ControlDeposito />);

    escanear('SN-123');
    await ingresarPin('9999');
    expect(await screen.findByText('PIN inválido')).toBeInTheDocument();
    expect(scans()).toHaveLength(1);

    await ingresarPin('1234');
    expect(await screen.findByText('Item escaneado → deposito')).toBeInTheDocument();
    expect(scans().at(-1)).toEqual({ codigo: 'SN-123', item_id: 5, operador_id: 7 });
  });

  it('sends the scan once when Enter is pressed twice in the PIN window', async () => {
    api.post.mockImplementation((url, body) => {
      if (url === PIN) return Promise.resolve({ data: { ok: true, operador_id: 7, nombre: 'Operador' } });
      return Promise.resolve({ data: body.operador_id ? EN_DEPOSITO : NECESITA_PIN });
    });
    render(<ControlDeposito />);

    escanear('SN-123');
    const pin = await screen.findByPlaceholderText('••••');
    fireEvent.change(pin, { target: { value: '1234' } });
    fireEvent.keyDown(pin, { key: 'Enter' });
    fireEvent.keyDown(pin, { key: 'Enter' });

    expect(await screen.findByText('Item escaneado → deposito')).toBeInTheDocument();
    expect(api.post.mock.calls.filter(([url]) => url === PIN)).toHaveLength(1);
    expect(scans()).toEqual([{ codigo: 'SN-123' }, { codigo: 'SN-123', item_id: 5, operador_id: 7 }]);
  });

  it('shows the message of a rejected scan', async () => {
    const detail = "No se encontró item activo con código 'NADA'";
    api.post.mockRejectedValue({ response: { status: 404, data: { detail } } });
    render(<ControlDeposito />);

    escanear('NADA');

    expect((await screen.findByText(detail)).className).toMatch(/feedbackError/);
  });

  it('says which code is ambiguous when an EAN matches several items', async () => {
    const message = 'Múltiples items activos con EAN 7790000000001. Escanear por serie.';
    // A dict `detail` without `code` arrives as the root of the body (`http_exception_handler`).
    api.post.mockRejectedValue({ response: { status: 409, data: { message, items: [] } } });
    render(<ControlDeposito />);

    escanear('7790000000001');

    expect(await screen.findByText(message)).toBeInTheDocument();
  });

  it('keeps the second message for its full time when two items are scanned in a row', async () => {
    vi.useFakeTimers();
    api.post.mockImplementation((url, { codigo }) =>
      Promise.resolve({ data: { requires_operador: false, item: ITEM, message: `Listo ${codigo}` } }),
    );
    render(<ControlDeposito />);

    escanear('SN-1');
    await act(() => vi.advanceTimersByTimeAsync(0));
    await act(() => vi.advanceTimersByTimeAsync(2000));
    escanear('SN-2');
    await act(() => vi.advanceTimersByTimeAsync(0));
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(screen.getByText('Listo SN-2')).toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(1500));
    expect(screen.queryByText('Listo SN-2')).not.toBeInTheDocument();
  });

  it('shows serie, caso and both scan dates of each item', async () => {
    render(<ControlDeposito />);

    const fila = (await screen.findByText('Router Inventado')).closest('tr');
    expect(within(fila).getByText('SN-123')).toBeInTheDocument();
    expect(within(fila).getByText('RMA-0009')).toBeInTheDocument();
    expect(within(fila).getByText(/20\/12\/26/)).toBeInTheDocument();
    expect(within(fila).getByText(/21\/12\/26/)).toBeInTheDocument();
  });

  it('names the serie in the No Baja confirmation', async () => {
    render(<ControlDeposito />);

    fireEvent.click(await screen.findByRole('button', { name: 'No baja' }));

    const info = screen.getByText('Serie:').closest('p');
    expect(info).toHaveTextContent('SN-123');
  });

  describe('old backlog', () => {
    const VIEJOS = '/rma-control-deposito/viejos';
    const ACTUAL = { ...ITEM, id: 1, serial_number: 'SN-ACTUAL', estado: 'pendiente', viejo: false };
    const VIEJO = { ...ITEM, id: 2, serial_number: 'SN-VIEJO', estado: 'pendiente', viejo: true };
    const EN_RMA = { ...ITEM, id: 3, serial_number: 'SN-RMA', estado: 'rma', viejo: false };

    beforeEach(() => {
      api.put.mockReset();
      api.put.mockResolvedValue({ data: { cambiados: 1, omitidos: 0 } });
      api.get.mockImplementation((url) => {
        const ver = url.includes('ver_viejos=true');
        if (url.includes('/stats')) {
          return Promise.resolve({ data: { pendiente: ver ? 2 : 1, rma: 1, deposito: 0, no_baja: 0, total: 2, viejos: 1837 } });
        }
        const items = ver ? [ACTUAL, EN_RMA, VIEJO] : [ACTUAL, EN_RMA];
        return Promise.resolve({ data: { items, total: items.length, page: 1, page_size: 50, total_pages: 1 } });
      });
    });

    const fila = (serie) => screen.getByText(serie).closest('tr');

    it('hides the old ones and says how many there are; the checkbox shows them with a tag', async () => {
      render(<ControlDeposito />);
      await screen.findByText('SN-ACTUAL');
      expect(screen.queryByText('SN-VIEJO')).not.toBeInTheDocument();

      fireEvent.click(await screen.findByRole('checkbox', { name: 'Ver viejos (1837)' }));

      await screen.findByText('SN-VIEJO');
      expect(within(fila('SN-VIEJO')).getByText('Viejo')).toBeInTheDocument();
      expect(within(fila('SN-ACTUAL')).queryByText('Viejo')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: /^2\s*Pendiente$/ })).toBeInTheDocument();
    });

    it('marks the selected pending items as old and reloads', async () => {
      render(<ControlDeposito />);
      await screen.findByText('SN-ACTUAL');
      expect(within(fila('SN-RMA')).queryByRole('checkbox')).not.toBeInTheDocument();
      const cargas = api.get.mock.calls.length;

      fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar SN-ACTUAL' }));
      fireEvent.click(screen.getByRole('button', { name: 'Marcar como viejos (1)' }));

      await screen.findByText('1 item marcado como viejo');
      expect(api.put).toHaveBeenCalledWith(VIEJOS, { ids: [1], viejo: true });
      expect(api.get.mock.calls.length).toBeGreaterThan(cargas);
      expect(screen.queryByRole('button', { name: /Marcar como viejos/ })).not.toBeInTheDocument();
    });

    it('with both kinds selected, each button acts only on its own', async () => {
      api.put.mockResolvedValue({ data: { cambiados: 0, omitidos: 1 } });
      render(<ControlDeposito />);
      fireEvent.click(await screen.findByRole('checkbox', { name: /^Ver viejos/ }));
      await screen.findByText('SN-VIEJO');

      fireEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar todos los pendientes' }));
      expect(screen.getByRole('button', { name: 'Marcar como viejos (1)' })).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Sacar de viejos (1)' }));

      await screen.findByText('Sin cambios: 1 ya había cambiado');
      expect(api.put).toHaveBeenCalledWith(VIEJOS, { ids: [2], viejo: false });
    });

    it('a slower answer to the previous view does not replace the current one', async () => {
      const respuestas = [];
      const responder = api.get.getMockImplementation();
      render(<ControlDeposito />);
      await screen.findByText('SN-ACTUAL');
      api.get.mockImplementation((url) =>
        url.includes('/stats') ? responder(url) : new Promise((r) => respuestas.push(() => responder(url).then(r))),
      );
      const ver = screen.getByRole('checkbox', { name: /^Ver viejos/ });
      fireEvent.click(ver);
      await waitFor(() => expect(respuestas).toHaveLength(1));
      fireEvent.click(ver);
      await waitFor(() => expect(respuestas).toHaveLength(2));

      await act(async () => respuestas[1]());
      await act(async () => respuestas[0]());

      expect(screen.getByText('SN-ACTUAL')).toBeInTheDocument();
      expect(screen.queryByText('SN-VIEJO')).not.toBeInTheDocument();
    });

    it('reloads with the filters of now when they changed while a mark was being saved', async () => {
      let terminar;
      api.put.mockReturnValue(new Promise((r) => (terminar = r)));
      render(<ControlDeposito />);
      fireEvent.click(await screen.findByRole('checkbox', { name: 'Seleccionar SN-ACTUAL' }));
      fireEvent.click(screen.getByRole('button', { name: 'Marcar como viejos (1)' }));
      fireEvent.click(screen.getByRole('checkbox', { name: /^Ver viejos/ }));
      await screen.findByText('SN-VIEJO');
      api.get.mockClear();

      await act(async () => terminar({ data: { cambiados: 1, omitidos: 0 } }));

      await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
      for (const [url] of api.get.mock.calls) expect(url).toContain('ver_viejos=true');
      expect(screen.getByText('SN-VIEJO')).toBeInTheDocument();
    });

    it('does not say there are none while the count is unknown', async () => {
      const responder = api.get.getMockImplementation();
      api.get.mockImplementation((url) => (url.includes('/stats') ? Promise.reject(new Error('offline')) : responder(url)));
      render(<ControlDeposito />);
      await screen.findByText('SN-ACTUAL');

      expect(screen.getByRole('checkbox', { name: 'Ver viejos' })).toBeInTheDocument();
    });

    describe('an EAN of several items', () => {
      const ITEMS = [
        { id: 11, estado: 'rma', serial_number: 'SN-V1', numero_caso: 'RMA-0101', producto_desc: 'Router Viejo', created_at: '2026-04-23T12:00:00+00:00' },
        { id: 12, estado: 'pendiente', serial_number: null, numero_caso: 'RMA-0102', producto_desc: 'Router Viejo', created_at: '2026-05-02T12:00:00+00:00' },
      ];
      const VARIOS = { response: { status: 409, data: { message: 'Hay 2 items con ese EAN', elegir: true, items: ITEMS } } };

      it('offers them, and scans the chosen one', async () => {
        api.post.mockRejectedValueOnce(VARIOS).mockResolvedValueOnce({
          data: { requires_operador: false, item: ITEM, action: 'rma_scan', message: 'Item escaneado → rma' },
        });
        render(<ControlDeposito />);

        escanear('7790000000001');
        const ventana = await screen.findByRole('dialog', { name: '¿Cuál es?' });
        expect(within(ventana).getByRole('button', { name: /SN-V1.*En RMA.*RMA-0101/ })).toBeInTheDocument();
        expect(within(ventana).getByRole('button', { name: /Sin serie.*Pendiente.*RMA-0102/ })).toBeInTheDocument();
        fireEvent.click(within(ventana).getByRole('button', { name: /RMA-0102/ }));

        expect(await screen.findByText('Item escaneado → rma')).toBeInTheDocument();
        expect(scans()).toEqual([{ codigo: '7790000000001' }, { codigo: '7790000000001', item_id: 12 }]);
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      });

      it('the PIN window says which one was chosen, and finishes that one', async () => {
        const elegido = { ...ITEM, id: 12, serial_number: null, numero_caso: 'RMA-0102' };
        api.post
          .mockRejectedValueOnce(VARIOS)
          .mockResolvedValueOnce({ data: { ...NECESITA_PIN, item: elegido } })
          .mockResolvedValueOnce({ data: { ok: true, operador_id: 7 } })
          .mockResolvedValueOnce({ data: EN_DEPOSITO });
        render(<ControlDeposito />);

        escanear('7790000000001');
        fireEvent.click(await screen.findByRole('button', { name: /RMA-0102/ }));
        expect(await screen.findByText('Sin serie · RMA-0102')).toBeInTheDocument();
        await ingresarPin('1234');

        expect(await screen.findByText('Item escaneado → deposito')).toBeInTheDocument();
        expect(scans().at(-1)).toEqual({ codigo: '7790000000001', item_id: 12, operador_id: 7 });
      });

      it('takes the focus, so another scan does not go through behind it, and Escape closes it', async () => {
        api.post.mockRejectedValueOnce(VARIOS);
        render(<ControlDeposito />);

        escanear('7790000000001');
        const ventana = await screen.findByRole('dialog', { name: '¿Cuál es?' });
        expect(ventana).toHaveFocus();
        fireEvent.keyDown(ventana, { key: 'Escape' });

        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(screen.getByPlaceholderText('Escanear serie o EAN...')).toHaveFocus();
      });

      it('closing it scans nothing', async () => {
        api.post.mockRejectedValueOnce(VARIOS);
        render(<ControlDeposito />);

        escanear('7790000000001');
        const ventana = await screen.findByRole('dialog', { name: '¿Cuál es?' });
        fireEvent.click(within(ventana).getByRole('button', { name: 'Cancelar' }));

        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
        expect(scans()).toHaveLength(1);
      });
    });

    it('shows why a mark failed and keeps the selection', async () => {
      api.put.mockRejectedValue({ response: { data: { detail: 'Sin permiso' } } });
      render(<ControlDeposito />);
      fireEvent.click(await screen.findByRole('checkbox', { name: 'Seleccionar SN-ACTUAL' }));
      fireEvent.click(screen.getByRole('button', { name: 'Marcar como viejos (1)' }));

      expect(await screen.findByText('Sin permiso')).toBeInTheDocument();
      expect(screen.getByRole('checkbox', { name: 'Seleccionar SN-ACTUAL' })).toBeChecked();
    });
  });
});
