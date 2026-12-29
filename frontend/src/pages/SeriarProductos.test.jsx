import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import { monitor, memory, purchase, purchases } from '../test/serialsFixtures';
import SeriarProductos from './SeriarProductos';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

const refusal = (status, message) => ({ response: { status, data: { error: { code: 'CONFLICT', message } } } });
let tabs;
let list;

beforeEach(() => {
  vi.clearAllMocks();
  tabs = [];
  list = purchases;
  api.get.mockImplementation(async (url) => {
    if (url === '/config-operaciones/tabs') return { data: tabs };
    if (url === '/serial-units/purchases') return { data: list };
    if (url === '/serial-units/purchases/7') return { data: purchase() };
    throw new Error(url);
  });
});

const open = async (path = '/seriar-productos?compra=7') => {
  render(<MemoryRouter initialEntries={[path]}><SeriarProductos /></MemoryRouter>);
  return path.includes('compra') ? screen.findByLabelText('Serie o EAN') : null;
};
const row = (name) => screen.getByRole('button', { name }).closest('li');
const scan = (field, code) => userEvent.type(field, `${code}{Enter}`);

describe('Seriar productos', () => {
  it('lists the purchases that wait for serials and opens one', async () => {
    await open('/seriar-productos');
    expect(await screen.findByText('Compra N° P-1204, Proveedor Demo SRL')).toBeInTheDocument();
    expect(screen.getByText(/Llegó el 28\/12\/2026 · 2 productos llevan serie · Sin controlar: faltan 8 series/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Seriar 8' }));
    expect(await screen.findByLabelText('Serie o EAN')).toHaveFocus();
    await userEvent.click(screen.getByRole('button', { name: 'Elegir otra compra' }));
    expect(await screen.findByText('Compras con unidades sin serie')).toBeInTheDocument();
  });

  it('a finished purchase is found by searching, to correct it', async () => {
    await open('/seriar-productos');
    await screen.findByRole('button', { name: 'Seriar 8' });
    list = { enabled: true, purchases: [{ ...purchases.purchases[0], state: 'controlado', missing: 0 }] };
    await userEvent.type(screen.getByPlaceholderText('Número de compra o proveedor'), '1204');
    await userEvent.click(await screen.findByRole('button', { name: 'Ver series' }));
    expect(api.get).toHaveBeenCalledWith('/serial-units/purchases', { params: { q: '1204' } });
    expect(await screen.findByRole('button', { name: 'Quitar SN-1' })).toBeInTheDocument();
  });

  it('says so while it is turned off', async () => {
    list = { enabled: false, purchases: [] };
    await open('/seriar-productos');
    expect(await screen.findByText('La carga de series todavía no está encendida.')).toBeInTheDocument();
  });

  it('says what each product has and what is missing', async () => {
    await open();
    expect(within(row('Monitor demo 24" IPS')).getByText('Faltan 4 de 6')).toBeInTheDocument();
    expect(within(row('Monitor demo 24" IPS')).getAllByText('Falta la serie')).toHaveLength(4);
    expect(within(row('Monitor demo 24" IPS')).getByText(/Llegaron 6 · En stock 2 · 4 sin serie, todavía no se venden/)).toBeInTheDocument();
    expect(within(row('Memoria demo 8 GB')).getByText('Seriar 4')).toBeInTheDocument();
    expect(within(row('Disco demo 480 GB')).getByText('1 de 1')).toBeInTheDocument();
    expect(screen.getByText('Monitor demo 24" IPS: faltan 4 de 6')).toBeInTheDocument();
  });

  it('loads a serial on the product being scanned', async () => {
    const field = await open();
    api.post.mockResolvedValue({ data: { purchase: purchase([monitor('SN-1', 'SN-2', 'SN-3'), memory()]), rejected: null } });
    await scan(field, 'SN-3');
    expect(await screen.findByText('Serie SN-3. Van 3 de 6.')).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/serial-units/purchases/7', {
      line: { oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 50, pod_id: 1, item_id: 501 },
      serial: 'SN-3',
      operador_id: null,
    });
    expect(field).toHaveValue('');
    expect(field).toHaveFocus();
  });

  it('a line of an order made in Pricing goes by its own id', async () => {
    const ofNew = (line, id) => ({ ...line, oc_comp_id: null, oc_bra_id: null, oc_poh_id: null, pod_id: null, supplier_order_line_id: id });
    const lines = [ofNew(monitor('SN-1'), 31), ofNew(monitor(), 32)]; // the same product, for two depots
    api.get.mockImplementation(async (url) => ({ data: url === '/serial-units/purchases/N26' ? purchase(lines) : [] }));
    const field = await open('/seriar-productos?compra=N26');
    api.post.mockResolvedValue({ data: { purchase: purchase(lines), rejected: null } });
    await userEvent.click(screen.getAllByRole('button', { name: 'Monitor demo 24" IPS' })[1]);
    await scan(field, 'SN-9');
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/serial-units/purchases/N26', {
      line: { supplier_order_line_id: 32, item_id: 501 }, serial: 'SN-9', operador_id: null,
    }));
  });

  it('the EAN of another product changes to it, without loading anything', async () => {
    const field = await open();
    await scan(field, '7790000000024');
    expect(await screen.findByText('Memoria demo 8 GB: seriar 4')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    api.post.mockResolvedValue({ data: { purchase: purchase([monitor('SN-1', 'SN-2'), memory('M-1')]), rejected: null } });
    await scan(field, 'M-1');
    await screen.findByText('Serie M-1. Van 1 de 4.');
    expect(api.post.mock.calls[0][1].line.item_id).toBe(502);
  });

  it('scans faster than the answers are all sent, in order, and a refusal is not hidden by the next one', async () => {
    const field = await open();
    let answerFirst;
    api.post
      .mockImplementationOnce(() => new Promise((resolve) => { answerFirst = resolve; }))
      .mockResolvedValueOnce({ data: { purchase: purchase([monitor('SN-1', 'SN-2', 'SN-4'), memory()]), rejected: null } });
    await scan(field, 'SN-1');
    await scan(field, 'SN-4');
    expect(api.post).toHaveBeenCalledTimes(1);
    answerFirst({ data: { purchase: purchase(), rejected: { serial: 'SN-1', code: 'taken', reason: 'Es de Monitor demo: la cargó Operador Demo el 28/12/2026 10:42' } } });
    expect(await screen.findByText('Serie SN-4. Van 3 de 6.')).toBeInTheDocument();
    expect(screen.getByText('Esa serie ya está cargada')).toBeInTheDocument();
    expect(screen.getByText(/SN-1: Es de Monitor demo: la cargó Operador Demo/)).toBeInTheDocument();
    expect(api.post.mock.calls.map(([, body]) => body.serial)).toEqual(['SN-1', 'SN-4']);
  });

  it('touching another product does not take the scans that were still waiting', async () => {
    const field = await open();
    let answerFirst;
    api.post
      .mockImplementationOnce(() => new Promise((resolve) => { answerFirst = resolve; }))
      .mockResolvedValue({ data: { purchase: purchase([monitor('SN-1', 'SN-2', 'SN-3'), memory()]), rejected: null } });
    await scan(field, 'SN-3');
    await scan(field, 'SN-4');
    await userEvent.click(screen.getByRole('button', { name: 'Memoria demo 8 GB' }));
    await scan(field, 'M-1');
    answerFirst({ data: { purchase: purchase([monitor('SN-1', 'SN-2', 'SN-3'), memory()]), rejected: null } });
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(3));
    expect(api.post.mock.calls.map(([, body]) => [body.serial, body.line.item_id])).toEqual([['SN-3', 501], ['SN-4', 501], ['M-1', 502]]);
    expect(await screen.findByText('Memoria demo 8 GB: seriar 4')).toBeInTheDocument();
  });

  it('a serial GBP has is loaded with a notice that the next scan does not hide', async () => {
    const field = await open();
    const loaded = (notice) => ({ data: { purchase: purchase([monitor('SN-1', 'SN-2', 'SN-3'), memory()]), rejected: null, notice } });
    let answerFirst;
    api.post.mockImplementationOnce(() => new Promise((resolve) => { answerFirst = resolve; })).mockResolvedValueOnce(loaded(null));
    await scan(field, 'SN-3');
    await scan(field, 'SN-4');
    answerFirst(loaded('En GBP esta serie es de otro producto: Disco demo'));
    expect(await screen.findByText('Serie SN-4. Van 3 de 6.')).toBeInTheDocument();
    expect(screen.getByText(/En GBP esta serie es de otro producto: Disco demo\. Revisá que sea la de esta caja/)).toBeInTheDocument();
  });

  it('a refusal says why and leaves everything as it was', async () => {
    const field = await open();
    api.post.mockRejectedValue(refusal(409, 'Sobra 1: llegaron 6 y ya tienen serie 6'));
    await scan(field, 'SN-9');
    expect(await screen.findByText('No se cargó SN-9')).toBeInTheDocument();
    expect(screen.getByText('Sobra 1: llegaron 6 y ya tienen serie 6')).toBeInTheDocument();
    expect(within(row('Monitor demo 24" IPS')).getByText('Faltan 4 de 6')).toBeInTheDocument();
  });

  it('without an answer it reads the purchase again instead of saying it was not loaded', async () => {
    const field = await open();
    api.post.mockRejectedValue(new Error('Network Error'));
    api.get.mockResolvedValueOnce({ data: purchase([monitor('SN-1', 'SN-2', 'SN-3'), memory()]) });
    await scan(field, 'SN-3');
    expect(await screen.findByText('SN-3: fijate abajo cómo quedó antes de seguir.')).toBeInTheDocument();
    expect(within(row('Monitor demo 24" IPS')).getByText('Faltan 3 de 6')).toBeInTheDocument();
    api.get.mockRejectedValueOnce(new Error('Network Error'));
    await scan(field, 'SN-4');
    expect(await screen.findByText(/SN-4: no sabemos si se guardó/)).toBeInTheDocument();
  });

  it('says that there are more purchases than the ones it lists', async () => {
    list = { ...purchases, more: true };
    await open('/seriar-productos');
    expect(await screen.findByText(/Se ven las 2 últimas que llegaron/)).toBeInTheDocument();
  });

  it('the cross takes a serial out', async () => {
    const field = await open();
    api.delete.mockResolvedValue({ data: purchase([monitor('SN-2'), memory()]) });
    await userEvent.click(screen.getByRole('button', { name: 'Quitar SN-1' }));
    expect(await screen.findByText(/SN-1 salió del stock/)).toBeInTheDocument();
    expect(api.delete).toHaveBeenCalledWith('/serial-units/101', { params: { operador_id: undefined } });
    expect(within(row('Monitor demo 24" IPS')).getByText('Faltan 5 de 6')).toBeInTheDocument();
    expect(field).toHaveFocus();
  });

  it('asks for the PIN and sends whose it is', async () => {
    tabs = [{ tab_key: 'scan', page_path: '/seriar-productos', timeout_minutos: 15, activo: true }];
    api.post.mockImplementation(async (url) =>
      url.endsWith('validar-pin')
        ? { data: { ok: true, operador_id: 3, nombre: 'Operador Demo' } }
        : { data: { purchase: purchase(), rejected: null } },
    );
    render(<MemoryRouter initialEntries={['/seriar-productos?compra=7']}><SeriarProductos /></MemoryRouter>);
    expect(await screen.findByText('Identificación requerida')).toBeInTheDocument();
    expect(screen.queryByLabelText('Serie o EAN')).toBeNull();
    await userEvent.type(screen.getByRole('textbox'), '1234');
    const field = await screen.findByLabelText('Serie o EAN', {}, { timeout: 3000 });
    await scan(field, 'SN-3');
    await waitFor(() => expect(api.post).toHaveBeenLastCalledWith('/serial-units/purchases/7', expect.objectContaining({ operador_id: 3 })));
  });
});
