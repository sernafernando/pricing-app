/** Scanning the units of a sale before its invoice (odoo-roadmap I, captures 7 to 11): in the sale, and in the depot. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Link, MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import { INVOICES } from '../test/saleInvoicesFixtures';
import { SHIPMENTS } from '../test/saleShipmentsFixtures';
import { ANSWERS, SALE_LINES, SALE_PRODUCTS, WAITING, units } from '../test/saleUnitsFixtures';
import { PEDIDO, UNITS_OFF, responder, responderPost } from '../test/ventaFueraPedidosFixtures';
import SeriarProductos from './SeriarProductos';
import VentaFueraPedidos from './VentaFueraPedidos';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
const listeners = new Set();
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: (_channel, tell) => listeners.add(tell) }));
vi.mock('../components/clientes/ClienteAltaModal', () => ({ default: () => null }));

const URL = '/sale-units/41';
let sale;
let answer;
let pedido;
const calls = (method, url) => api[method].mock.calls.filter(([asked]) => asked === url);

beforeEach(() => {
  vi.clearAllMocks();
  listeners.clear();
  localStorage.clear();
  sale = units();
  answer = ANSWERS.same;
  pedido = { ...PEDIDO, lineas: SALE_LINES };
  api.get.mockImplementation(async (url) => {
    if (url === '/config-operaciones/tabs') return { data: [] };
    if (url === '/sale-units') return { data: WAITING };
    if (url.endsWith('/envios')) return { data: SHIPMENTS.loaded };
    return responder({ '/41': pedido, '/productos/elegidos': SALE_PRODUCTS, units: sale, '/41/documentos': INVOICES.ready })(url);
  });
  api.post.mockImplementation(async (url, body) =>
    url.startsWith(URL) ? { data: { sale, answer } } : responderPost(pedido)(url, body));
  api.delete.mockImplementation(async () => ({ data: { sale, answer: null } }));
});

const openSale = async () => {
  render(<MemoryRouter initialEntries={['/ventas-fuera-pedidos?venta=41']}><VentaFueraPedidos /></MemoryRouter>);
  await screen.findByRole('heading', { name: /N° 41/ });
};
const openDepot = async (path = '/seriar-productos?modo=ventas&venta=41') => {
  render(<MemoryRouter initialEntries={[path]}><SeriarProductos /></MemoryRouter>);
};
const field = () => screen.findByLabelText('Serie o EAN');
const unitsOf = (name) => within(screen.getByRole('group', { name: `Unidades de ${name}` }));
const invoiceBox = () => within(screen.getByRole('region', { name: 'Factura' }));

describe('Scanning a sale', () => {
  it('shows what is missing, and what each line has', async () => {
    await openSale();
    await field();
    expect(screen.getByText('Faltan 10 de 20 unidades')).toBeInTheDocument();
    expect(screen.getByText('1 monitor, 7 mouse, 1 memoria y 1 disco')).toBeInTheDocument();
    const monitor = unitsOf('Monitor demo 24" IPS');
    expect(monitor.getByText('2 de 3 seriados')).toBeInTheDocument();
    expect(monitor.getAllByText('Falta la serie')).toHaveLength(1);
    const mouse = unitsOf('Mouse inalámbrico demo');
    expect(mouse.getByText('EAN correcto, 5 sumados')).toBeInTheDocument();
    expect(mouse.getByText('Faltan 7')).toBeInTheDocument();
    const pc = unitsOf('PC demo B: 16 GB, disco 480 GB');
    expect(pc.getByText('3 de 5 partes')).toBeInTheDocument();
    expect(pc.getByText('Verificado')).toBeInTheDocument();
    expect(screen.getByText('No es mercadería: no hay nada que pistolear.')).toBeInTheDocument();
    expect(invoiceBox().queryByText('Lista para facturar')).toBeNull();
  });

  it('sends each reading, in order, and offers to count the equal ones', async () => {
    await openSale();
    await userEvent.type(await field(), ' EAN-1 {Enter}EAN-2{Enter}');
    await waitFor(() => expect(calls('post', URL)).toHaveLength(2));
    expect(calls('post', URL).map(([, body]) => body.code)).toEqual(['EAN-1', 'EAN-2']);
    const quantity = await screen.findByLabelText('Cuántas quedan iguales');
    expect(quantity).toHaveValue('7');
    await userEvent.clear(quantity);
    await userEvent.type(quantity, '8');
    expect(screen.getByRole('button', { name: 'Sumar iguales' })).toBeDisabled();
    await userEvent.type(quantity, '{Backspace}3');
    await userEvent.click(screen.getByRole('button', { name: 'Sumar 3 iguales' }));
    expect(calls('post', `${URL}/count`)[0][1]).toEqual({ item_id: 702, quantity: 3, by_hand: false });
    expect(await field()).toHaveFocus();
  });

  it('says what a wrong reading was', async () => {
    answer = ANSWERS.other;
    await openSale();
    await userEvent.type(await field(), 'X{Enter}');
    expect(await screen.findByText(ANSWERS.other.title)).toBeInTheDocument();
    expect(screen.getByText(ANSWERS.other.text)).toBeInTheDocument();
  });

  it('asks which one it is when two products share the EAN', async () => {
    answer = { tone: 'warning', title: 'Ese EAN es de dos productos de esta venta', text: 'Elegí cuál es la caja:', item_id: null, left: 0, choices: [{ item_id: 702, name: 'Negro' }, { item_id: 709, name: 'Blanco' }] };
    await openSale();
    await userEvent.type(await field(), 'SAME{Enter}');
    await userEvent.click(await screen.findByRole('button', { name: 'Blanco' }));
    expect(calls('post', URL)[1][1]).toEqual({ code: 'SAME', item_id: 709 });
  });

  it('counts by hand the box without EAN: only products without serial', async () => {
    await openSale();
    await field();
    await userEvent.click(screen.getByRole('button', { name: 'No tiene EAN' }));
    const which = screen.getByLabelText('Producto sin EAN');
    expect(within(which).getAllByRole('option').map((o) => o.textContent)).toEqual(['Elegí el producto', 'Mouse inalámbrico demo (faltan 7)']);
    await userEvent.selectOptions(which, '702');
    await userEvent.click(screen.getByRole('button', { name: 'Sumar 7 a mano' }));
    expect(calls('post', `${URL}/count`)[0][1]).toEqual({ item_id: 702, quantity: 7, by_hand: true });
    expect(screen.queryByLabelText('Producto sin EAN')).toBeNull();
  });

  it('takes out a serial, and starts a count over', async () => {
    await openSale();
    await field();
    await userEvent.click(screen.getByRole('button', { name: 'Quitar MD24-7F3K9047' }));
    await userEvent.click(screen.getByRole('button', { name: 'Quitar lo contado de Mouse inalámbrico demo' }));
    await waitFor(() => expect(api.delete.mock.calls.map(([url]) => url)).toEqual([`${URL}/units/7011`, `${URL}/products/702`]));
  });

  it('complete: there is nothing to scan and the invoice says it is ready', async () => {
    sale = units(true);
    await openSale();
    expect(await screen.findByText('Está todo pistoleado')).toBeInTheDocument();
    expect(screen.getByText('20 de 20')).toBeInTheDocument();
    expect(screen.queryByLabelText('Serie o EAN')).toBeNull();
    expect(await invoiceBox().findByText('Lista para facturar')).toBeInTheDocument();
    expect(invoiceBox().getByText('Las 20 unidades están pistoleadas.')).toBeInTheDocument();
  });

  it("somebody else's scan arrives, and the invoice box is read again", async () => {
    await openSale();
    await field();
    const read = () => calls('get', '/ventas-fuera-pedidos/41/documentos').length;
    const before = read();
    sale = units(true);
    await act(async () => listeners.forEach((tell) => tell({ data: { document_kind: 'sales_order', document_id: 41 } })));
    expect(await screen.findByText('Está todo pistoleado')).toBeInTheDocument();
    await waitFor(() => expect(read()).toBeGreaterThan(before));
  });

  it('what is left over can be taken out', async () => {
    sale = units(true, { left_over: [{ item_id: 709, name: 'Teclado demo', serials: [{ id: 5, serial: 'T-1' }], counted: 0 }] });
    await openSale();
    expect(await screen.findByText('Sobra 1 de lo pistoleado: Teclado demo')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Quitar T-1' }));
    expect(api.delete).toHaveBeenCalledWith(`${URL}/units/5`);
  });

  it('with changes that are not saved, says that it scans the saved one', async () => {
    await openSale();
    await field();
    await userEvent.type(screen.getByRole('textbox', { name: 'Cantidad de Mouse inalámbrico demo' }), '0');
    expect(screen.getByText(/Se pistolea la venta como está guardada/)).toBeInTheDocument();
  });

  it('invoiced: its serials are seen and nothing can be taken out', async () => {
    pedido = { ...pedido, estado: 'confirmado', editable: false };
    sale = units(true, { can_change: false });
    await openSale();
    expect(await screen.findByText('MD24-7F3K9012')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Quitar/ })).toBeNull();
  });

  it('says which unit of an invoiced sale came back', async () => {
    pedido = { ...pedido, estado: 'confirmado', editable: false };
    sale = units(true, { can_change: false });
    sale.lines[0].parts[0].serials[0].returned = true;
    await openSale();
    expect(await screen.findByText('MD24-7F3K9012 (devuelta)')).toBeInTheDocument();
    expect(screen.getByText('MD24-7F3K9047')).toBeInTheDocument();
  });

  it('turned off, the sale is as always', async () => {
    sale = UNITS_OFF;
    await openSale();
    await waitFor(() => expect(calls('get', URL)).not.toHaveLength(0));
    expect(screen.queryByRole('region', { name: 'Pistoleo' })).toBeNull();
    expect(screen.queryByRole('group', { name: /Unidades de/ })).toBeNull();
    expect(invoiceBox().queryByText('Lista para facturar')).toBeNull();
  });

  it('a late answer of another sale neither hides the one that is open nor offers to count in it', async () => {
    const other = { ...pedido, id: 42 };
    const answers = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) => {
      if (url === '/sale-units/42') return { data: units(true, { id: 42 }) };
      return url === '/ventas-fuera-pedidos/42' ? { data: other } : answers(url);
    });
    render(
      <MemoryRouter initialEntries={['/ventas-fuera-pedidos?venta=41']}>
        <Link to="/ventas-fuera-pedidos?venta=42">the other one</Link>
        <VentaFueraPedidos />
      </MemoryRouter>,
    );
    await userEvent.type(await field(), 'EAN-1{Enter}');
    expect(await screen.findByRole('button', { name: 'Sumar 7 iguales' })).toBeInTheDocument();
    let late;
    api.post.mockImplementationOnce(() => new Promise((resolve) => { late = resolve; }));
    await userEvent.type(await field(), 'EAN-1{Enter}');
    await userEvent.click(screen.getByRole('link', { name: 'the other one' }));
    await screen.findByRole('heading', { name: 'Borrador N° 42' });
    expect(await screen.findByText('Está todo pistoleado')).toBeInTheDocument();
    await act(async () => late({ data: { sale, answer: ANSWERS.same } }));
    expect(screen.getByText('Está todo pistoleado')).toBeInTheDocument();
    expect(screen.queryByText(ANSWERS.same.title)).toBeNull();
  });

  it('a refusal that comes late is still there on going back to its sale', async () => {
    const answers = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) => {
      if (url === '/sale-units/42') return { data: units(false, { id: 42 }) };
      return url === '/ventas-fuera-pedidos/42' ? { data: { ...pedido, id: 42 } } : answers(url);
    });
    render(
      <MemoryRouter initialEntries={['/ventas-fuera-pedidos?venta=41']}>
        <Link to="/ventas-fuera-pedidos?venta=41">one</Link>
        <Link to="/ventas-fuera-pedidos?venta=42">other</Link>
        <VentaFueraPedidos />
      </MemoryRouter>,
    );
    let late;
    api.post.mockImplementationOnce(() => new Promise((resolve) => { late = resolve; }));
    api.post.mockImplementationOnce(async () => ({ data: { sale: units(false, { id: 42 }), answer: ANSWERS.same } }));
    await userEvent.type(await field(), 'WRONG{Enter}');
    await userEvent.click(screen.getByRole('link', { name: 'other' }));
    await screen.findByRole('heading', { name: 'Borrador N° 42' });
    await userEvent.type(await field(), 'EAN-1{Enter}'); // waits for the other one
    await act(async () => late({ data: { sale, answer: ANSWERS.other } }));
    expect(await screen.findByText(ANSWERS.same.title)).toBeInTheDocument();
    expect(screen.queryByText(ANSWERS.other.title)).toBeNull();
    await userEvent.click(screen.getByRole('link', { name: 'one' }));
    expect(await screen.findByText(ANSWERS.other.title)).toBeInTheDocument();
  });

  it('a lost answer: what there is now is read, and it says so', async () => {
    await openSale();
    const input = await field();
    const before = calls('get', URL).length;
    api.post.mockRejectedValueOnce(new Error('Network Error'));
    await userEvent.type(input, 'SN-9{Enter}');
    expect(await screen.findByText('Se cortó la conexión')).toBeInTheDocument();
    expect(calls('get', URL).length).toBe(before + 1);
  });
});

describe('Scanning a sale in the depot', () => {
  it('lists the ones that wait, and opens one without prices and with its label', async () => {
    await openDepot('/seriar-productos?modo=ventas');
    expect(await screen.findByText('Venta N° 41, Comercio Demo SA')).toBeInTheDocument();
    expect(screen.getByText('Faltan 10 de 20 unidades: 1 monitor, 7 mouse, 1 memoria y 1 disco')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Pistolear la venta 41' }));
    expect(await screen.findByRole('heading', { name: 'Venta N° 41' })).toBeInTheDocument();
    expect(await screen.findByText('Comercio Demo SA · sale el 29/12 con Logística Demo Norte')).toBeInTheDocument();
    expect(await field()).toHaveFocus();
    expect(screen.getByText('× 12')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Imprimir etiqueta' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Volver a la lista' }));
    expect(await screen.findByRole('heading', { name: 'Ventas para pistolear' })).toBeInTheDocument();
  });

  it('says so while it is turned off', async () => {
    sale = UNITS_OFF;
    await openDepot();
    expect(await screen.findByText('El pistoleo de las ventas todavía no está encendido.')).toBeInTheDocument();
    expect(screen.queryByLabelText('Serie o EAN')).toBeNull();
  });
});
