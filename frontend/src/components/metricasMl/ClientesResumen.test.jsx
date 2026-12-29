/**
 * Ventas por fuera's "Clientes" view (vpf-vendedores-multi PR2, Daniela D1): one row per customer from
 * `/ml-metricas/board/clientes` under the page's own filters, read-only. Default columns and the rest in a column
 * picker; Venta, ticket and the totals follow the page's "Con IVA" switch; cost, Total Gauss and markup only when the
 * backend sends them; a row opens the customer's detail.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../../services/api';
import ClientesResumen from './ClientesResumen';
import { pedirChats } from './clientesChats';
import { mlPublicationsPresetsAPI } from '../../services/mlPublicationsPresets';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
// The column widths, per user on the server (owner L3 "hacé que las columnas se pueda resizear").
vi.mock('../../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: { getLayout: vi.fn(), saveLayout: vi.fn() },
}));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const cliente = (codigo, nombre, extra) => ({
  cliente: `c:${codigo}`,
  nombre,
  codigo,
  vendedores: ['Vendedora Uno'],
  unidades: 2,
  compras: 2,
  devoluciones_unidades: 0,
  devoluciones_importe: 0,
  ventas_sin_iva: 1000,
  ventas_con_iva: 1210,
  ticket_promedio: 500,
  variacion_pct: null,
  primera_compra: '2026-08-20',
  ultima_compra: '2026-09-20',
  dias_sin_comprar: 10,
  frecuencia_dias: 15.5,
  atrasado: false,
  condicion_venta: '01-Contado',
  condiciones_venta: ['01-Contado'],
  top_marcas: ['MarcaUno'],
  top_rubros: ['Cat'],
  cuit: null,
  condicion_iva: null,
  razon_social: null,
  localidad: null,
  provincia: null,
  telefono: null,
  email: null,
  telefonos: [],
  emails: [],
  vendedor_cliente: { sm_id: null, nombre: null, fuente: null, gbp_sm_id: 10, gbp_nombre: 'Vendedor ML', asignable: false },
  lista_precios: null,
  ...extra,
});
const RESPUESTA = {
  rows: [
    cliente('100', 'CLIENTE A', {
      vendedores: ['Vendedor Dos', 'Vendedora Uno'],
      ventas_sin_iva: 3000,
      ventas_con_iva: 3420,
      ticket_promedio: 1500,
      variacion_pct: 200,
      devoluciones_unidades: 1,
      devoluciones_importe: 2000,
      devoluciones_importe_con_iva: 2210,
      condicion_venta: '06-Tienda Nube',
      condiciones_venta: ['06-Tienda Nube', '01-Contado'],
      top_marcas: ['MarcaDos', 'MarcaUno'],
      cuit: '20000000001',
      telefono: '0000-0000',
      email: 'cliente.a@example.com',
      telefonos: [{ id: null, valor: '0000-0000', fuente: 'gbp' }],
      emails: [{ id: null, valor: 'cliente.a@example.com', fuente: 'gbp' }],
      vendedor_cliente: { sm_id: 5, nombre: 'Vendedora Uno', fuente: 'gbp', gbp_sm_id: 5, gbp_nombre: 'Vendedora Uno', asignable: false },
      lista_precios: 'Lista 3',
      costo: 2449.5,
      total_gauss: 550.5,
      markup_pct: 22.5,
    }),
    cliente('200', 'CLIENTE B', { dias_sin_comprar: 27, frecuencia_dias: 2, atrasado: true, costo: 800, total_gauss: 200, markup_pct: 25 }),
  ],
  datos_desde: '2026-08-20',
  consumidor_final_operaciones: 3,
};
const PARAMS = { canal: 'fuera', costo: 'costo_d', vendedores: 'Vendedora Uno' };

const header = (name) => screen.queryByRole('columnheader', { name: new RegExp(`^${name}`) });
const firstCells = () =>
  screen
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[0].textContent);

const linea = (articulo, marca, unidades, sin, con) => ({ articulo, marca, unidades, importe_sin_iva: sin, importe_con_iva: con });
const COMPRAS = {
  compras: [
    {
      operacion_id: 3,
      fecha: '2026-09-22',
      documento: 'Nc A 0009-00070004',
      devolucion: true,
      vendedor: 'Vendedor Dos',
      unidades: -1,
      importe_sin_iva: -2000,
      importe_con_iva: -2210,
      lineas: [linea('LIBRO EJEMPLO', 'MarcaDos', -1, -2000, -2210)],
    },
    {
      operacion_id: 2,
      fecha: '2026-09-20',
      documento: 'Fc A 0009-00070003',
      devolucion: false,
      vendedor: 'Vendedor Dos',
      unidades: 2,
      importe_sin_iva: 4000,
      importe_con_iva: 4420,
      lineas: [linea('LIBRO EJEMPLO', 'MarcaDos', 2, 4000, 4420)],
    },
  ],
};

const LLAMADAS = { llamadas: [], ultimo_contacto: null, ultimo_contacto_canal: null, dias_sin_contacto: null };

beforeEach(() => {
  perms.granted = [];
  mlPublicationsPresetsAPI.getLayout.mockReset().mockResolvedValue({ columns: null, preset_activo_id: null });
  mlPublicationsPresetsAPI.saveLayout.mockReset().mockResolvedValue({});
  api.post.mockReset();
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/ml-metricas/board/clientes/compras') return Promise.resolve({ data: COMPRAS });
    if (url === '/ml-metricas/board/clientes/llamadas') return Promise.resolve({ data: LLAMADAS });
    return Promise.resolve({ data: RESPUESTA });
  });
});

describe('ClientesResumen', () => {
  it("asks the customers with the page's filters, shows the default columns and the totals without VAT", async () => {
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    expect(await screen.findByRole('table', { name: 'Clientes' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/ml-metricas/board/clientes', { params: PARAMS, signal: expect.anything() });
    // Sorted by Venta, highest first.
    // Each with its position in the ranking.
    expect(firstCells()).toEqual(['1CLIENTE A', '2CLIENTE B']);
    for (const name of ['Cliente', 'Vendedor', 'Unidades', 'Venta sin IVA', 'Compras', 'Ticket prom\\.', 'Última compra', 'Sin comprar', 'Variación']) {
      expect(header(name)).toBeInTheDocument();
    }
    for (const name of ['Atrasado', 'CUIT', 'Teléfono', 'Email', 'Lista de precios', 'Condición de venta', 'Primera compra', 'Devoluciones', 'Total Gauss']) {
      expect(header(name)).toBeNull();
    }
    const a = screen.getByRole('cell', { name: /CLIENTE A/ }).closest('tr');
    // A long name stays on one line, cut, the whole name in its tooltip.
    expect(within(a).getByTitle('CLIENTE A')).toHaveTextContent('CLIENTE A');
    // Several salespeople: the first and how many more, every one in the tooltip.
    expect(within(a).getByTitle('Vendedor Dos, Vendedora Uno')).toHaveTextContent('Vendedor Dos +1');
    expect(within(a).getByText('20/09/2026')).toBeInTheDocument();
    expect(within(a).getByText('▲ +200,0%')).toBeInTheDocument();
    // Without data in the previous period a customer has no change: the header says since when there is data.
    expect(within(header('Variación')).getByTitle('Contra el período anterior. Hay datos desde 20/08/2026')).toBeInTheDocument();
    const b = screen.getByRole('cell', { name: /CLIENTE B/ }).closest('tr');
    // Late for its rhythm: Sin comprar says so (its own Atrasado column is in the picker).
    expect(within(b).getByTitle('Atrasado: suele comprar cada 2 días')).toHaveTextContent('27 d');

    const totales = screen.getByRole('region', { name: 'Totales de clientes' });
    // Stat blocks (owner 16/12): each figure under its label.
    const stat = (label) => within(totales).getByText(label).closest('div');
    expect(stat('Clientes')).toHaveTextContent('Clientes2');
    expect(stat('Venta sin IVA')).toHaveTextContent('Venta sin IVA$ 4.000,00');
    expect(screen.getByText(/3 comprobantes a consumidor final/)).toBeInTheDocument();
  });

  // Owner 09/12: "si quiero achicar la última columna no me deja por que la tabla está clavada al borde".
  it('the table is as wide as its columns from the first paint, so the last column can be narrowed', async () => {
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    const table = await screen.findByRole('table', { name: 'Clientes' });
    const widths = [...table.querySelectorAll('col')].map((col) => col.style.width);
    expect(widths.every((width) => /^\d+px$/.test(width))).toBe(true);
    const total = widths.reduce((sum, width) => sum + parseInt(width, 10), 0);
    expect(table.style.width).toBe(`${total}px`);
  });

  it("follows the page's Con IVA switch: Venta, ticket and the totals with VAT", async () => {
    render(<ClientesResumen params={PARAMS} costo="costo_d" conIva />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    expect(header('Venta con IVA')).toBeInTheDocument();
    expect(header('Venta sin IVA')).toBeNull();
    const a = screen.getByRole('cell', { name: /CLIENTE A/ }).closest('tr');
    expect(within(a).getByText('$ 3.420,00')).toBeInTheDocument();
    // Returns follow the switch too.
    await userEvent.click(screen.getByRole('button', { name: 'Columnas' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Devoluciones' }));
    expect(within(a).getByText('1 u. · $ 2.210,00')).toBeInTheDocument();
    // The ticket with VAT: 3420 over 2 purchases.
    expect(within(a).getByText('$ 1.710,00')).toBeInTheDocument();
    const totales = screen.getByRole('region', { name: 'Totales de clientes' });
    expect(within(totales).getByText('$ 4.630,00')).toBeInTheDocument();
    expect(within(totales).getByText(/Venta con IVA/)).toBeInTheDocument();
  });

  it('the column picker shows the other columns; first purchase and returns say since when there is data', async () => {
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    await userEvent.click(screen.getByRole('button', { name: 'Columnas' }));
    for (const name of ['Atrasado', 'CUIT', 'Condición de venta', 'Primera compra', 'Devoluciones', 'Teléfono', 'Lista de precios']) {
      await userEvent.click(screen.getByRole('checkbox', { name }));
    }
    expect(header('CUIT')).toBeInTheDocument();
    expect(within(screen.getByRole('cell', { name: /CLIENTE B/ }).closest('tr')).getByText('Sí')).toBeInTheDocument();
    const a = screen.getByRole('cell', { name: /CLIENTE A/ }).closest('tr');
    expect(within(a).getByText('20000000001')).toBeInTheDocument();
    expect(within(a).getByText('Lista 3')).toBeInTheDocument();
    // The last purchase's condition, the mix (newest first) in its tooltip.
    expect(within(a).getByTitle('Condiciones: 06-Tienda Nube, 01-Contado')).toHaveTextContent('06-Tienda Nube');
    expect(within(a).getByText('1 u. · $ 2.000,00')).toBeInTheDocument();
    expect(within(header('Primera compra')).getByTitle('Desde 20/08/2026, el primer dato cargado')).toBeInTheDocument();
    expect(within(header('Devoluciones')).getByTitle('Desde 20/08/2026, el primer dato cargado')).toBeInTheDocument();
  });

  it('cost, Total Gauss and markup are offered only when the backend sends them', async () => {
    const { unmount } = render(<ClientesResumen params={PARAMS} costo="costo" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    await userEvent.click(screen.getByRole('button', { name: 'Columnas' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Costo (Costo)' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Total Gauss' }));
    expect(header('Total Gauss')).toBeInTheDocument();
    expect(header('Costo \\(Costo\\)')).toBeInTheDocument();
    unmount();

    api.get.mockReset();
    api.get.mockResolvedValue({
      // eslint-disable-next-line no-unused-vars -- dropping the profit keys, as the backend does without the permission
      data: { ...RESPUESTA, rows: RESPUESTA.rows.map(({ costo, total_gauss, markup_pct, ...row }) => row) },
    });
    render(<ClientesResumen params={PARAMS} costo="costo" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    await userEvent.click(screen.getByRole('button', { name: 'Columnas' }));
    expect(screen.getByRole('checkbox', { name: 'CUIT' })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Total Gauss' })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Markup' })).toBeNull();
  });

  it('each figure is offered by its own permission: with only the markup, no cost nor Total Gauss', async () => {
    api.get.mockReset();
    api.get.mockResolvedValue({ data: { ...RESPUESTA, rows: RESPUESTA.rows.map((row) => ({ ...row, costo: null, total_gauss: null })) } });
    render(<ClientesResumen params={PARAMS} costo="costo" ocultas={new Set(['costo', 'total_gauss'])} />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    await userEvent.click(screen.getByRole('button', { name: 'Columnas' }));
    expect(screen.getByRole('checkbox', { name: 'Markup' })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Total Gauss' })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Costo (Costo)' })).toBeNull();
  });

  it("a row opens the customer's detail: each purchase of the period, what, how much and when", async () => {
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await userEvent.click(await screen.findByRole('cell', { name: /CLIENTE A/ }));
    const detalle = screen.getByRole('region', { name: 'Cliente CLIENTE A' });
    // Asked with the page's filters and the customer.
    expect(api.get).toHaveBeenCalledWith('/ml-metricas/board/clientes/compras', { params: { ...PARAMS, cliente: 'c:100' } });
    // Its calls and last contact (anura-etapa1): the whole history, only the view's canal.
    expect(api.get).toHaveBeenCalledWith('/ml-metricas/board/clientes/llamadas', { params: { canal: 'fuera', cliente: 'c:100' } });
    expect(await within(detalle).findByText('Sin contacto registrado')).toBeInTheDocument();
    // The top brands and categories stay above the purchases.
    expect(within(detalle).getByText('MarcaDos, MarcaUno')).toBeInTheDocument();
    expect(within(detalle).getByText('cada 15,5 días')).toBeInTheDocument();
    expect(within(detalle).getByText('cliente.a@example.com')).toBeInTheDocument();
    const compras = await within(detalle).findByRole('table', { name: 'Compras de CLIENTE A' });
    const filas = within(compras).getAllByRole('row').slice(1);
    expect(filas.map((fila) => within(fila).getAllByRole('cell')[0].textContent)).toEqual(['22/09/2026', '20/09/2026']);
    expect(within(filas[0]).getByText('Nc A 0009-00070004')).toBeInTheDocument();
    expect(within(filas[0]).getByText('Devolución')).toBeInTheDocument();
    expect(within(filas[1]).getByText('LIBRO EJEMPLO')).toBeInTheDocument();
    expect(within(filas[1]).getByText('MarcaDos')).toBeInTheDocument();
    expect(within(filas[1]).getByText('$ 4.000,00')).toBeInTheDocument();
    expect(within(compras).getByRole('columnheader', { name: 'Importe sin IVA' })).toBeInTheDocument();
    await userEvent.click(within(detalle).getByRole('button', { name: 'Cerrar' }));
    expect(screen.queryByRole('region', { name: 'Cliente CLIENTE A' })).toBeNull();
  });

  it("the purchases follow the page's Con IVA switch", async () => {
    render(<ClientesResumen params={PARAMS} costo="costo_d" conIva />, { wrapper: MemoryRouter });
    await userEvent.click(await screen.findByRole('cell', { name: /CLIENTE A/ }));
    const compras = await screen.findByRole('table', { name: 'Compras de CLIENTE A' });
    expect(within(compras).getByRole('columnheader', { name: 'Importe con IVA' })).toBeInTheDocument();
    expect(within(compras).getByText('$ 4.420,00')).toBeInTheDocument();
    expect(within(compras).getByText('$ -2.210,00')).toBeInTheDocument();
  });

  it("the detail's contacts and vendedor (PR3): what is saved there shows on the row", async () => {
    perms.granted = ['clientes.editar_contacto'];
    api.post.mockResolvedValue({
      data: {
        telefonos: [{ id: 9, valor: '11 2345-6789', fuente: 'manual' }],
        emails: [],
        vendedor: { sm_id: null, nombre: null, fuente: null, gbp_sm_id: 10, gbp_nombre: 'Vendedor ML', asignable: false },
      },
    });
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await userEvent.click(await screen.findByRole('button', { name: 'Columnas' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Teléfono' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'Vendedor del cliente' }));
    const b = () => screen.getByRole('cell', { name: /CLIENTE B/ }).closest('tr');
    expect(within(b()).getByText('Sin asignar')).toBeInTheDocument();
    const a = screen.getByRole('cell', { name: /CLIENTE A/ }).closest('tr');
    expect(within(a).getByText('Vendedora Uno', { selector: 'td *, td' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('cell', { name: /CLIENTE B/ }));
    const detalle = screen.getByRole('region', { name: 'Cliente CLIENTE B' });
    await userEvent.type(within(detalle).getByRole('textbox', { name: 'Nuevo contacto' }), '11 2345-6789');
    await userEvent.click(within(detalle).getByRole('button', { name: 'Agregar' }));
    expect(api.post).toHaveBeenCalledWith('/clientes/200/contactos', { tipo: 'telefono', valor: '11 2345-6789' });
    expect(await within(b()).findByText('11 2345-6789')).toBeInTheDocument();
    expect(within(detalle).getByRole('list', { name: 'Teléfonos' })).toHaveTextContent('11 2345-6789Manual');
  });

  it('says when it could not load, and when there is nothing in the period', async () => {
    api.get.mockRejectedValueOnce(new Error('boom'));
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar la vista de clientes');
    api.get.mockResolvedValueOnce({ data: { rows: [], datos_desde: null, consumidor_final_operaciones: 0 } });
    render(<ClientesResumen params={{ ...PARAMS, marcas: 'Nada' }} costo="costo_d" />, { wrapper: MemoryRouter });
    expect(await screen.findByText('Sin clientes con ventas por fuera en el período')).toBeInTheDocument();
  });

  it("Mis clientes asks only the user's customers (usuario-vendedor S3) and says why there may be none", async () => {
    const user = userEvent.setup();
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    api.get.mockResolvedValueOnce({ data: { rows: [], datos_desde: null, consumidor_final_operaciones: 0 } });
    await user.click(screen.getByRole('checkbox', { name: 'Mis clientes' }));
    expect(api.get).toHaveBeenLastCalledWith('/ml-metricas/board/clientes', { params: { ...PARAMS, mios: true }, signal: expect.anything() });
    expect(
      await screen.findByText(
        'No tenés clientes en el período. Tus clientes son los del vendedor de GBP vinculado a tu usuario (Admin > Usuarios).',
      ),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('checkbox', { name: 'Mis clientes' }));
    expect(api.get).toHaveBeenLastCalledWith('/ml-metricas/board/clientes', { params: PARAMS, signal: expect.anything() });
  });

  // metricas-fuera-ranking-clientes L1: "falta el ranking de clientes como parte de las métricas por fuera."
  it("is a ranking: each customer's position by Venta and its share of the total, kept when sorting by another column", async () => {
    const user = userEvent.setup();
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    const fila = (nombre) => screen.getByTitle(nombre).closest('tr');
    expect(within(fila('CLIENTE A')).getByLabelText('Puesto 1')).toHaveTextContent('1');
    expect(within(fila('CLIENTE B')).getByLabelText('Puesto 2')).toHaveTextContent('2');
    // Its share of the total waits in the column picker, so the default columns still fit a 1440 screen.
    expect(header('% del total')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Columnas' }));
    await user.click(screen.getByRole('checkbox', { name: '% del total' }));
    expect(header('% del total')).toBeInTheDocument();
    expect(within(fila('CLIENTE A')).getByText('75,0%')).toBeInTheDocument();
    expect(within(fila('CLIENTE B')).getByText('25,0%')).toBeInTheDocument();
    // Sorted by Sin comprar (B first), each keeps its place in the ranking.
    await user.click(screen.getByRole('button', { name: /Sin comprar/ }));
    expect(firstCells()[0]).toMatch(/CLIENTE B/);
    expect(within(fila('CLIENTE B')).getByLabelText('Puesto 2')).toBeInTheDocument();
  });

  it('the ranking follows the Con IVA switch', async () => {
    api.get.mockResolvedValueOnce({
      data: {
        ...RESPUESTA,
        rows: [RESPUESTA.rows[0], { ...RESPUESTA.rows[1], ventas_sin_iva: 1000, ventas_con_iva: 6000 }],
      },
    });
    render(<ClientesResumen params={PARAMS} costo="costo_d" conIva />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    expect(within(screen.getByTitle('CLIENTE B').closest('tr')).getByLabelText('Puesto 1')).toBeInTheDocument();
  });

  // Daniela D1: "de mayor a menor, por unidades netas de devoluciones o por importe sin IVA".
  it('ranks by units net of returns once the table is sorted by Unidades, and keeps it when sorting by another column', async () => {
    api.get.mockResolvedValueOnce({
      data: { ...RESPUESTA, rows: [RESPUESTA.rows[0], { ...RESPUESTA.rows[1], unidades: 9 }] },
    });
    const user = userEvent.setup();
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    const fila = (nombre) => screen.getByTitle(nombre).closest('tr');
    expect(within(fila('CLIENTE A')).getByLabelText('Puesto 1')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Unidades/ }));
    expect(within(fila('CLIENTE B')).getByLabelText('Puesto 1')).toBeInTheDocument();
    expect(within(fila('CLIENTE A')).getByLabelText('Puesto 2')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Sin comprar/ }));
    expect(within(fila('CLIENTE B')).getByLabelText('Puesto 1')).toBeInTheDocument();
    // Back to Venta: the ranking is by importe again.
    await user.click(screen.getByRole('button', { name: /^Venta sin IVA/ }));
    expect(within(fila('CLIENTE A')).getByLabelText('Puesto 1')).toBeInTheDocument();
  });

  // L2: "y eso que linkee con el whatsapp, quiero que el pricing sea un sistema integral, que todo tenga que ver con todo."
  it("with whatsapp.ver, a customer with a chat links to it in the inbox; without one, no icon", async () => {
    perms.granted = ['whatsapp.ver'];
    api.post.mockResolvedValue({ data: { chats: { 100: 7 } } });
    const user = userEvent.setup();
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    const link = await screen.findByRole('link', { name: 'WhatsApp de CLIENTE A' });
    expect(api.post).toHaveBeenCalledWith('/whatsapp/chats/de-clientes', { cust_ids: [100, 200] });
    expect(link).toHaveAttribute('href', '/whatsapp?chat=7');
    expect(screen.queryByRole('link', { name: 'WhatsApp de CLIENTE B' })).toBeNull();
    // Following the link does not open the row's detail.
    await user.click(link);
    expect(screen.queryByRole('region', { name: 'Cliente CLIENTE A' })).toBeNull();
  });

  // Verify advisory A1: a long period can have more customers than one request takes (5000).
  it('asks the chats in batches and merges them', async () => {
    api.post
      .mockResolvedValueOnce({ data: { chats: { 1: 11, 3: 13 } } })
      .mockResolvedValueOnce({ data: { chats: { 5: 15 } } })
      .mockResolvedValueOnce({ data: { chats: {} } });
    expect(await pedirChats([1, 2, 3, 4, 5, 6, 7], 3)).toEqual({ 1: 11, 3: 13, 5: 15 });
    expect(api.post.mock.calls).toEqual([
      ['/whatsapp/chats/de-clientes', { cust_ids: [1, 2, 3] }],
      ['/whatsapp/chats/de-clientes', { cust_ids: [4, 5, 6] }],
      ['/whatsapp/chats/de-clientes', { cust_ids: [7] }],
    ]);
  });

  it('says so, discreetly, when the WhatsApp chats could not be loaded; the ranking still shows', async () => {
    perms.granted = ['whatsapp.ver'];
    api.post.mockRejectedValue(new Error('boom'));
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    expect(await screen.findByRole('status')).toHaveTextContent('No se pudieron cargar los chats de WhatsApp');
    expect(screen.getByRole('table', { name: 'Clientes' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /WhatsApp de/ })).toBeNull();
  });

  // Owner L3: "hacé que las columnas se pueda resizear" (the customer's name cut by the icons).
  describe('resizable columns, widths saved per user', () => {
    const colWidth = (index) => screen.getByRole('table', { name: 'Clientes' }).querySelectorAll('colgroup col')[index].style.width;
    const grip = (label) => screen.getByRole('separator', { name: `Ajustar ancho de ${label}` });

    it('every shown column has a grip; the width the user left comes back from the server', async () => {
      mlPublicationsPresetsAPI.getLayout.mockResolvedValue({ columns: { widths: { nombre: 320 } }, preset_activo_id: null });
      render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
      const table = await screen.findByRole('table', { name: 'Clientes' });
      expect(mlPublicationsPresetsAPI.getLayout).toHaveBeenCalledWith('metricas_clientes');
      const headers = table.querySelectorAll('thead th[data-column]');
      expect(screen.getAllByRole('separator', { name: /^Ajustar ancho de / })).toHaveLength(headers.length);
      await waitFor(() => expect(colWidth(0)).toBe('320px'));
    });

    it('a width the user sets is saved for this view; a double click goes back to the default', async () => {
      render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
      await screen.findByRole('table', { name: 'Clientes' });
      // jsdom has no layout: the header measures 200 px when the arrow starts from it.
      const rect = vi
        .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
        .mockReturnValue({ width: 200, height: 20, top: 0, left: 0, right: 200, bottom: 20, x: 0, y: 0 });
      grip('Cliente').focus();
      await userEvent.keyboard('{ArrowRight}');
      rect.mockRestore();
      const ultimo = () => mlPublicationsPresetsAPI.saveLayout.mock.calls.at(-1);
      await waitFor(() => expect(ultimo()?.[1].columns.widths).toEqual({ nombre: 210 }), { timeout: 2000 });
      expect(ultimo()[0]).toBe('metricas_clientes');
      expect(colWidth(0)).toBe('210px');
      fireEvent.doubleClick(grip('Cliente'));
      await waitFor(() => expect(ultimo()[1].columns).not.toHaveProperty('widths'), { timeout: 2000 });
    });
  });

  it('without whatsapp.ver it never asks for chats nor shows the icon', async () => {
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    expect(api.post).not.toHaveBeenCalled();
    expect(screen.queryByRole('link', { name: /WhatsApp de/ })).toBeNull();
  });

  it("with clientes.ver each customer links to its ficha in Clientes; without it, no link", async () => {
    perms.granted = ['clientes.ver'];
    const { unmount } = render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    expect(await screen.findByRole('link', { name: 'Ficha de CLIENTE A' })).toHaveAttribute('href', '/clientes?cliente=100');
    expect(screen.getByRole('link', { name: 'Ficha de CLIENTE B' })).toHaveAttribute('href', '/clientes?cliente=200');
    unmount();
    perms.granted = [];
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    expect(screen.queryByRole('link', { name: /Ficha de/ })).toBeNull();
  });
});

// Owner L4 (metricas-fuera-ranking-clientes): Daniela's "ranking por marcas" is THIS ranking filtered by brand -- which
// customers buy brand X most. The page owns the Marca filter (one state); the ranking shows it next to its own controls.
describe('ClientesResumen: the ranking by brand (L4)', () => {
  const MARCAS = { marcas: ['MarcaUno', 'MarcaDos'], categorias: [], subcategorias: [], pms: [] };
  const VACIO = { marcas: [], categorias: ['Cat'], subcategorias: [], pms: [] };

  it('offers the Marca multi-select in its bar; a pick goes to the page filter, the rest kept', async () => {
    const onChange = vi.fn();
    render(
      <ClientesResumen params={PARAMS} costo="costo_d" filtroMarcas={{ value: VACIO, onChange, options: MARCAS }} />,
      { wrapper: MemoryRouter },
    );
    await screen.findByRole('table', { name: 'Clientes' });
    const barra = screen.getByRole('group', { name: 'Filtrar el ranking por marca' });
    expect(within(barra).getAllByRole('button').map((b) => b.textContent)).toEqual(['Marca']);
    await userEvent.click(within(barra).getByRole('button', { name: 'Marca' }));
    await userEvent.click(screen.getByRole('checkbox', { name: 'MarcaDos' }));
    expect(onChange).toHaveBeenCalledWith({ ...VACIO, marcas: ['MarcaDos'] });
    expect(screen.queryByText(/^Solo compras de/)).toBeNull();
  });

  it('with brands chosen the totals say whose purchases rank the customers', async () => {
    render(
      <ClientesResumen params={{ ...PARAMS, marcas: 'MarcaUno,MarcaDos' }} costo="costo_d" filtroMarcas={{ value: { ...VACIO, marcas: ['MarcaUno', 'MarcaDos'] }, onChange: vi.fn(), options: MARCAS }} />,
      { wrapper: MemoryRouter },
    );
    await screen.findByRole('table', { name: 'Clientes' });
    expect(api.get).toHaveBeenCalledWith('/ml-metricas/board/clientes', { params: { ...PARAMS, marcas: 'MarcaUno,MarcaDos' }, signal: expect.anything() });
    expect(screen.getByText('Solo compras de MarcaUno, MarcaDos')).toBeInTheDocument();
    // The button counts the chosen brands, like the page's.
    expect(within(screen.getByRole('group', { name: 'Filtrar el ranking por marca' })).getByRole('button', { name: /^Marca/ })).toHaveTextContent('Marca2');
  });

  it('without the page filter it shows no brand control', async () => {
    render(<ClientesResumen params={PARAMS} costo="costo_d" />, { wrapper: MemoryRouter });
    await screen.findByRole('table', { name: 'Clientes' });
    expect(screen.queryByRole('group', { name: 'Filtrar el ranking por marca' })).toBeNull();
  });
});
