/** CRM → Venta por fuera (odoo-migracion-plan P5): what is entered is what is saved, and nothing is lost or guessed. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render as montar, screen, waitFor, within } from '@testing-library/react';
import { Link, MemoryRouter } from 'react-router-dom';
import userEvent from '@testing-library/user-event';
import VentaFueraPedidos from './VentaFueraPedidos';
import api from '../services/api';
import { INVOICES } from '../test/saleInvoicesFixtures';
import { CHARGE, TYPED, WAIVED } from '../test/saleShipmentsFixtures';
import {
  APAGADO,
  CABLE,
  EN_ODOO,
  MONITOR_PRUEBA,
  MOUSE,
  OPCIONES,
  PASANDO,
  PEDIDO,
  PEDIDO_CONFIRMADO,
  responder,
  responderPost,
  withShipping,
} from '../test/ventaFueraPedidosFixtures';

let permisos;
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => permisos.includes(codigo) }),
}));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
const oyentes = new Set();
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: (_canal, avisar) => oyentes.add(avisar) }));
/** Another person did something with that sale. */
const llega = (id) => act(async () => oyentes.forEach((avisar) => avisar({ data: { document_kind: 'sales_order', document_id: id } })));
// The customer window has its own tests: here, only what it hands over.
vi.mock('../components/clientes/ClienteAltaModal', () => ({
  default: ({ onCreated, onElegido }) => (
    <div role="dialog" aria-label="Nuevo cliente">
      <button onClick={() => onCreated({ cust_id: 501 })}>crear</button>
      <button onClick={() => onElegido({ cust_id: 504 })}>usar existente</button>
    </div>
  ),
}));

const URL = '/ventas-fuera-pedidos';
// The address says which sale a notice opens.
const render = (pagina, ruta = URL) => montar(<MemoryRouter initialEntries={[ruta]}>{pagina}</MemoryRouter>);
const chat = () => screen.queryByRole('region', { name: 'Mensajes e historial' });
const leidas = (url) => api.get.mock.calls.filter(([leida]) => leida === url).length;
const guardados = () => api.post.mock.calls.filter(([url]) => url === URL);
const campo = (nombre, de) => screen.getByRole('textbox', { name: `${nombre} de ${de}` });
const datosDeLaVenta = () => within(screen.getByRole('region', { name: 'Datos de la venta' }));
const total = () => datosDeLaVenta().getByText('Total', { selector: 'dt' }).parentElement;
const guardar = () => screen.getByRole('button', { name: 'Guardar borrador' });
const error = (status, message) => Object.assign(new Error(message), { response: { status, data: { error: { message } } } });

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  oyentes.clear();
  permisos = ['ventas_fuera.enter_orders', 'clientes.crear'];
  api.get.mockImplementation(responder());
  api.post.mockImplementation(responderPost({ ...PEDIDO, id: 42 }));
  api.put.mockResolvedValue({ data: { ...PEDIDO, actualizado_el: 'despues' } });
});

async function buscar(user, campo, texto, resultado) {
  await user.type(screen.getByRole('searchbox', { name: campo }), texto);
  const lista = await screen.findByRole('list', { name: `Resultados: ${campo}` });
  await user.click(within(lista).getByRole('button', { name: resultado }));
}

/** The page opens on the list: a new sale is one click away. */
async function empezar(user) {
  await user.click(screen.getByRole('button', { name: 'Nueva venta' }));
}

const volver = () => screen.queryByRole('button', { name: 'Volver a la lista' });

async function abrirBorrador(user) {
  if (volver()) await user.click(volver());
  await user.click(await screen.findByRole('button', { name: /Abrir la venta 41/ }));
  await screen.findByRole('heading', { name: 'Borrador N° 41' });
}

describe('Venta por fuera', () => {
  it('marks a trial product where it is chosen and in its line, and no other', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '/productos': [CABLE, MONITOR_PRUEBA] }));
    render(<VentaFueraPedidos />);
    await empezar(user);
    await user.type(screen.getByRole('searchbox', { name: 'Producto' }), 'prueba');
    const results = within(await screen.findByRole('list', { name: 'Resultados: Producto' }));
    expect(results.getByRole('button', { name: /Cable de red/ })).not.toHaveTextContent('de prueba');
    expect(results.getByRole('button', { name: /Monitor de prueba/ })).toHaveTextContent('Producto de prueba');
    await user.click(results.getByRole('button', { name: /Monitor de prueba/ }));
    const line = campo('Cantidad', 'Monitor de prueba').closest('li');
    expect(within(line).getByText('Producto de prueba')).toBeVisible();
    await buscar(user, 'Producto', 'cable', /Cable de red/);
    expect(screen.getAllByText('Producto de prueba')).toHaveLength(1);
  });

  it('enters a sale: customer, seller, a price of Tienda and a typed one', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await empezar(user);
    await buscar(user, 'Cliente', 'comercio', /Comercio Demo SA/);
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Vendedor' }), 'Ana Demo');
    await buscar(user, 'Producto', 'demo', /Cable de red/);
    await buscar(user, 'Producto', 'demo', /Mouse/);

    const precio = campo('Precio con IVA', CABLE.descripcion); // the screen opens in the way sellers work
    expect(precio).toHaveValue(''); // which price is the normal one is not decided: none is put
    await user.click(screen.getByRole('button', { name: `Usar Gremio en ${CABLE.descripcion}` }));
    expect(precio).toHaveValue('1546,38');
    await user.click(screen.getByRole('button', { name: `Usar Sugerido en ${CABLE.descripcion}` }));
    expect(precio).toHaveValue('1675,25');
    await user.clear(precio);
    await user.type(precio, '1.000');
    const cantidad = campo('Cantidad', CABLE.descripcion);
    await user.clear(cantidad);
    await user.type(cantidad, '10');
    expect(await screen.findByText('Sin IVA $ 826,45 · Markup -22,4 %')).toBeVisible();
    expect(screen.getByText('Está por debajo del costo.')).toBeVisible(); // it warns, and saves it
    expect(total()).toHaveTextContent('$ 10.000,00');
    expect(screen.getByRole('button', { name: /Usar Gremio en Mouse/ })).toBeDisabled();
    expect(screen.getByText('Falta completar 1 línea: no está en el total.')).toBeVisible();
    await user.type(campo('Precio con IVA', MOUSE.descripcion), '110,50');
    expect(screen.queryByText(/Falta completar/)).toBeNull();
    // At once, without waiting for the figures: they are asked before saving.
    await user.click(guardar());
    expect(await screen.findByRole('status')).toHaveTextContent('Se guardó el borrador N° 42.');
    expect(total()).toHaveTextContent('$ 10.110,50');
    expect(guardados()).toEqual([
      [
        URL,
        {
          pricing_cust_id: 501,
          sm_id: 11,
          lineas: [
            { item_id: 7001, cantidad: 10, fijo: false, modo: 'con_iva', valor: '1000.00' },
            { item_id: 7002, cantidad: 1, fijo: false, modo: 'con_iva', valor: '110.50' },
          ],
          total: '10110.50',
          request_key: expect.any(String),
        },
      ],
    ]);

    // Saved again, it is the same one, with the prices that were saved.
    await user.click(guardar());
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(`${URL}/42`, expect.anything()));
    expect(api.put.mock.calls[0][1].lineas[0]).toEqual({ item_id: 7001, cantidad: 10, fijo: false, linea_id: 901 });
    expect(guardados()).toHaveLength(1);
  });

  it('a new sale keeps its key until it is saved, so a lost answer does not save it twice', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await empezar(user);
    const cargar = async () => {
      await buscar(user, 'Cliente', 'comercio', /Comercio Demo SA/);
      await user.selectOptions(await screen.findByRole('combobox', { name: 'Vendedor' }), 'Ana Demo');
      await buscar(user, 'Producto', 'demo', /Cable de red/);
      await user.type(campo('Precio con IVA', CABLE.descripcion), '1000');
    };
    await cargar();
    const responde = responderPost({ ...PEDIDO, id: 42 });
    let perdidas = 1;
    api.post.mockImplementation((url, cuerpo) =>
      url === URL && perdidas-- > 0 ? Promise.reject(new Error('Network Error')) : responde(url, cuerpo),
    );
    await user.click(guardar());
    expect(await screen.findByRole('alert')).toBeVisible();
    await user.click(guardar());
    expect(await screen.findByRole('status')).toHaveTextContent('Se guardó el borrador N° 42.');

    await user.click(screen.getByRole('button', { name: 'Nueva venta' }));
    await cargar();
    await user.click(guardar());
    await waitFor(() => expect(guardados()).toHaveLength(3));
    const claves = guardados().map(([, cuerpo]) => cuerpo.request_key);
    expect(claves[0]).toMatch(/^[0-9a-f-]{36}$/);
    expect(claves[1]).toBe(claves[0]);
    expect(claves[2]).not.toBe(claves[0]);
  });

  it('the way of typing changes what is shown, not the price, and it is remembered', async () => {
    const user = userEvent.setup();
    const { unmount } = render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    expect(await screen.findByDisplayValue('121,61')).toBe(campo('Precio con IVA', CABLE.descripcion));
    await user.click(screen.getByRole('button', { name: 'Sin IVA' }));
    expect(campo('Precio sin IVA', CABLE.descripcion)).toHaveValue('100,5');
    expect(campo('Precio sin IVA', MOUSE.descripcion)).toHaveValue('1000');
    await user.click(screen.getByRole('button', { name: 'Markup %' }));
    expect(campo('Markup %', CABLE.descripcion)).toHaveValue('-90,56');
    expect(campo('Markup %', MOUSE.descripcion)).toBeDisabled();
    expect(screen.getByText('Sin costo: no se puede usar el markup.')).toBeVisible();
    await user.click(guardar());
    await screen.findByText('Se guardó el borrador N° 41.');
    expect(api.put.mock.calls[0][1].lineas.map((l) => l.linea_id)).toEqual([901, 902]);

    const markup = campo('Markup %', CABLE.descripcion);
    await user.clear(markup);
    await user.type(markup, '30');
    expect(await screen.findByText('Con IVA $ 1.675,25 · Sin IVA $ 1.384,50')).toBeVisible();
    unmount();
    render(<VentaFueraPedidos />);
    await empezar(user);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Markup %' })).toHaveAttribute('aria-pressed', 'true'));
  });

  it('who may not see markups has no trace of them', async () => {
    const user = userEvent.setup();
    localStorage.setItem('ventaFuera.precio.', 'markup');
    api.get.mockImplementation(responder({ '/opciones': { ...OPCIONES, ver_markup: false } }));
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    expect(await screen.findByText('Sin IVA $ 100,50')).toBeVisible();
    expect(screen.queryByText(/markup/i)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Markup %' })).toBeNull();
  });

  it('the price of the order is spread, what is fixed stays, and it is undone', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await screen.findByDisplayValue('121,61');
    await user.click(screen.getByRole('button', { name: `Fijar el precio de ${MOUSE.descripcion}` }));
    const pedido = screen.getByRole('textbox', { name: 'Total del pedido con IVA' });
    await user.type(pedido, '2.000{Enter}');
    expect(await screen.findByDisplayValue('298,33')).toBe(campo('Precio con IVA', CABLE.descripcion));
    expect(total()).toHaveTextContent('$ 2.000,00');
    expect(campo('Precio con IVA', MOUSE.descripcion)).toHaveValue('1105');
    await user.click(screen.getByRole('button', { name: 'Deshacer' }));
    expect(await screen.findByDisplayValue('121,61')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Deshacer' })).toBeNull();
    // A line typed after the spread is newer than it: nothing is left to undo there.
    await user.type(pedido, '2.000{Enter}');
    await screen.findByDisplayValue('298,33');
    await user.clear(campo('Precio con IVA', CABLE.descripcion));
    await user.type(campo('Precio con IVA', CABLE.descripcion), '5');
    expect(screen.queryByRole('button', { name: 'Deshacer' })).toBeNull();
    expect(campo('Precio con IVA', MOUSE.descripcion)).toHaveValue('1105');
  });

  it('there is nothing to undo once it is saved: the prices of before are not in the server any more', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await screen.findByDisplayValue('121,61');
    await user.type(screen.getByRole('textbox', { name: 'Total del pedido con IVA' }), '2.000{Enter}');
    await screen.findByRole('button', { name: 'Deshacer' });
    await user.click(guardar());
    await screen.findByText('Se guardó el borrador N° 41.');
    expect(screen.queryByRole('button', { name: 'Deshacer' })).toBeNull();
  });

  it('the markup of the order leaves out what has no cost, and says it', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await user.click(screen.getByRole('button', { name: 'Markup %' }));
    await user.type(screen.getByRole('textbox', { name: 'Markup del pedido, %' }), '25');
    await user.click(screen.getByRole('button', { name: 'Aplicar al pedido' }));
    await waitFor(() => expect(campo('Markup %', CABLE.descripcion)).toHaveValue('25'));
    expect(await screen.findByText(`El markup no cuenta lo que no tiene costo: ${MOUSE.descripcion}.`)).toBeVisible();
    await waitFor(() => expect(screen.getByText('Markup del pedido').parentElement).toHaveTextContent('25 %'));
    await user.click(guardar());
    await screen.findByText('Se guardó el borrador N° 41.');
    const [cable, mouse] = api.put.mock.calls[0][1].lineas;
    expect([cable.modo, cable.valor, mouse.linea_id]).toEqual(['markup', '25.00', 902]);
  });

  it('says why the price of the order cannot be reached, and changes nothing', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await screen.findByDisplayValue('121,61');
    const pedido = screen.getByRole('textbox', { name: 'Total del pedido con IVA' });
    await user.type(pedido, '12.5{Enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent('Precio: por ejemplo 1.234,50');
    api.post.mockRejectedValueOnce(error(422, 'Todas las líneas están fijas.'));
    await user.clear(pedido);
    await user.type(pedido, '10{Enter}');
    expect(await screen.findByText('Todas las líneas están fijas.')).toBeVisible();
    expect(campo('Precio con IVA', CABLE.descripcion)).toHaveValue('121,61');
  });

  it('figures that could not be calculated can be asked again, and nothing is saved meanwhile', async () => {
    const user = userEvent.setup();
    api.post.mockRejectedValue(error(500, 'Sin importes'));
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    expect(await screen.findByRole('alert')).toHaveTextContent('Sin importes');
    await user.click(guardar());
    await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2));
    expect(api.put).not.toHaveBeenCalled();
    api.post.mockImplementation(responderPost());
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(total()).toHaveTextContent('$ 1.469,82'));
  });

  it('shows what cannot be chosen, with the reason', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await empezar(user);
    await user.type(screen.getByRole('searchbox', { name: 'Cliente' }), 'comercio');
    expect(await screen.findByRole('button', { name: /Comercio Cerrado.*Está inactivo/ })).toBeDisabled();
    await user.type(screen.getByRole('searchbox', { name: 'Producto' }), 'demo');
    expect(await screen.findByRole('button', { name: /Libro demo.*Su IVA todavía no está habilitado/ })).toBeDisabled();
  });

  describe('what is not in Odoo yet', () => {
    const pedidos = () => api.post.mock.calls.filter(([url]) => url === `${URL}/odoo`).map(([, cuerpo]) => cuerpo);
    const elegirAmbos = async (user) => {
      await empezar(user);
      await buscar(user, 'Cliente', 'comercio', /Comercio Viejo/);
      await buscar(user, 'Producto', 'demo', /Teclado demo/);
    };
    const faltan = (aviso) => ({ cliente: aviso, productos: { 7003: aviso } });

    it('is chosen, passes by itself, and then says nothing', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        api.post.mockImplementation(responderPost(PEDIDO, faltan(PASANDO)));
        api.get.mockImplementation(responder({ '/odoo': faltan(PASANDO) }));
        render(<VentaFueraPedidos />);
        await elegirAmbos(user);
        await waitFor(() => expect(screen.getAllByText('Pasando a Odoo…')).toHaveLength(2));
        expect(pedidos()).toEqual([
          { cust_id: 502, item_ids: [] },
          { cust_id: null, item_ids: [7003] },
        ]);
        api.get.mockImplementation(responder());
        await act(() => vi.advanceTimersByTimeAsync(3_000));
        expect(screen.queryByText('Pasando a Odoo…')).toBeNull();
        const leidas = api.get.mock.calls.length;
        await act(() => vi.advanceTimersByTimeAsync(120_000));
        expect(api.get.mock.calls).toHaveLength(leidas); // nothing left to ask
      } finally {
        vi.useRealTimers();
      }
    });

    it.each([
      ['the pass is off', faltan(APAGADO)],
      ['the request fails', new Error('red')],
    ])('the sale is saved all the same when %s', async (_caso, odoo) => {
      const user = userEvent.setup();
      api.post.mockImplementation(responderPost({ ...PEDIDO, id: 42 }, odoo));
      api.get.mockImplementation(responder({ '/odoo': odoo }));
      render(<VentaFueraPedidos />);
      await elegirAmbos(user);
      if (!(odoo instanceof Error)) expect(await screen.findAllByText(APAGADO.texto)).toHaveLength(2);
      await user.selectOptions(screen.getByRole('combobox', { name: 'Vendedor' }), 'Ana Demo');
      await user.type(campo('Precio con IVA', 'Teclado demo'), '1000');
      await user.click(guardar());
      expect(await screen.findByText('Se guardó el borrador N° 42.')).toBeVisible();
      expect(guardados()[0][1]).toMatchObject({ pricing_cust_id: 502, lineas: [{ item_id: 7003 }] });
    });

    it("another customer does not show the first one's notice", async () => {
      const user = userEvent.setup();
      api.get.mockImplementation(responder({ '/odoo': { ...EN_ODOO, cliente: PASANDO } }));
      render(<VentaFueraPedidos />);
      await empezar(user);
      await buscar(user, 'Cliente', 'comercio', /Comercio Viejo/);
      expect(await screen.findByText('Pasando a Odoo…')).toBeVisible();
      api.get.mockImplementation(responder({ '/odoo': new Error('red') }));
      await user.click(screen.getByRole('button', { name: 'Cambiar cliente' }));
      await buscar(user, 'Cliente', 'comercio', /Comercio Demo SA/);
      expect(screen.queryByText('Pasando a Odoo…')).toBeNull();
    });

    it('why it cannot be invoiced is read again when it arrives', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
        api.get.mockImplementation(responder({ '/odoo': { cliente: PASANDO, productos: { 7001: APAGADO } } }));
        render(<VentaFueraPedidos />);
        await abrirBorrador(user);
        await screen.findByText('Pasando a Odoo…');
        expect(pedidos()).toEqual([]); // opening a saved sale chooses nothing
        const antes = leidas(`${URL}/41/documentos`);
        api.get.mockImplementation(responder({ '/odoo': { cliente: null, productos: { 7001: APAGADO } } }));
        await act(() => vi.advanceTimersByTimeAsync(3_000));
        await waitFor(() => expect(leidas(`${URL}/41/documentos`)).toBeGreaterThan(antes));
      } finally {
        vi.useRealTimers();
      }
    });
  });

  it('says what is missing and saves nothing', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await empezar(user);
    await user.click(guardar());
    expect(await screen.findByRole('alert')).toHaveTextContent('Falta elegir el cliente, el vendedor, un producto.');
    await abrirBorrador(user);
    const precio = campo('Precio con IVA', MOUSE.descripcion);
    for (const [texto, problema] of [
      ['12.5', 'Precio: por ejemplo 1.234,50'],
      ['0', 'Precio: por ejemplo 1.234,50'],
      ['', 'Falta el precio'],
    ]) {
      await user.clear(precio);
      if (texto) await user.type(precio, texto);
      await user.click(guardar());
      expect(await screen.findByText(problema)).toBeVisible();
    }
    expect(guardados()).toHaveLength(0);
    expect(api.put).not.toHaveBeenCalled();
  });

  it('opens a draft again and sends which version it had read', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    expect(screen.getByRole('combobox', { name: 'Vendedor' })).toHaveDisplayValue('Ana Demo');
    await user.click(screen.getByRole('button', { name: /Quitar Mouse/ }));
    await user.click(guardar());
    await screen.findByText('Se guardó el borrador N° 41.');
    expect(api.put).toHaveBeenCalledWith(`${URL}/41`, {
      pricing_cust_id: 501,
      sm_id: 11,
      lineas: [{ item_id: 7001, cantidad: 3, fijo: false, linea_id: 901 }],
      total: '364.82',
      actualizado_el: PEDIDO.actualizado_el,
    });
  });

  it('keeps what was typed when somebody else changed the sale', async () => {
    const user = userEvent.setup();
    api.put.mockRejectedValue(error(409, 'Alguien cambió esta venta.'));
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await user.click(guardar());
    expect(await screen.findByRole('alert')).toHaveTextContent('Alguien cambió esta venta.');
    expect(screen.getByRole('textbox', { name: /Precio con IVA de Mouse/ })).toHaveValue('1105');
  });

  it('asks before losing changes', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await empezar(user);
    await buscar(user, 'Producto', 'demo', /Mouse/);
    await user.click(volver());
    const aviso = screen.getByRole('alertdialog');
    await user.click(within(aviso).getByRole('button', { name: 'Seguir con esta venta' }));
    expect(screen.getByRole('heading', { name: 'Venta nueva' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Nueva venta' }));
    await user.click(screen.getByRole('button', { name: 'Descartar los cambios' }));
    expect(screen.queryByRole('textbox', { name: /Mouse/ })).toBeNull();
    await buscar(user, 'Producto', 'demo', /Mouse/);
    await user.click(volver());
    await user.click(screen.getByRole('button', { name: 'Descartar los cambios' }));
    expect(await screen.findByRole('button', { name: /Abrir la venta 41/ })).toBeVisible();
    expect(volver()).toBeNull();
  });

  it('no other sale is opened while one is being saved: its number would go to the wrong one', async () => {
    const user = userEvent.setup();
    let responderGuardado;
    api.put.mockReturnValue(new Promise((resolve) => (responderGuardado = resolve)));
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await user.click(guardar());
    expect(screen.getByRole('button', { name: 'Nueva venta' })).toBeDisabled();
    expect(volver()).toBeDisabled();
    responderGuardado({ data: PEDIDO });
    await screen.findByText('Se guardó el borrador N° 41.');
    expect(screen.getByRole('button', { name: 'Nueva venta' })).toBeEnabled();
  });

  it('the sellers that could not be read can be asked again without losing the sale', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '/opciones': error(500, 'Sin vendedores') }));
    render(<VentaFueraPedidos />);
    await empezar(user);
    await buscar(user, 'Producto', 'demo', /Mouse/);
    expect(screen.getByRole('alert')).toHaveTextContent('Sin vendedores');
    api.get.mockImplementation(responder());
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Vendedor' })).toBeEnabled());
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('textbox', { name: /Cantidad de Mouse/ })).toBeVisible();
  });

  it('an invoiced sale is opened as it was saved, with its invoice and nothing to change', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    const abrir = await screen.findByRole('button', { name: /Abrir la venta 40/ });
    const fila = abrir.closest('tr');
    expect(within(fila).getByText('Factura A 00001-00000007')).toBeVisible();
    expect(within(fila).getByText('PRUEBA · ARCA homologación')).toBeVisible();
    await user.click(abrir);
    expect(await screen.findByRole('heading', { name: 'Venta N° 40' })).toBeVisible();
    const datos = within(screen.getByRole('region', { name: 'Datos de la venta' }));
    expect(datos.getByText(CABLE.descripcion)).toBeVisible();
    expect(datos.getByText('$ 1.469,82')).toBeVisible();
    expect(datos.queryAllByRole('textbox')).toHaveLength(0);
    expect(datos.queryAllByRole('button')).toHaveLength(0);
    const factura = within(screen.getByRole('region', { name: 'Factura' }));
    expect(await factura.findByText('Factura A 00001-00000007')).toBeVisible();
    expect(chat()).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Nueva venta' }));
    expect(screen.getByRole('button', { name: 'Guardar borrador' })).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Factura' })).toBeNull();
  });

  it('a draft that is invoiced stops being one, and a refused one is opened again to correct it', async () => {
    const user = userEvent.setup();
    permisos.push('ventas_fuera.issue_invoices');
    const enviada = { ...PEDIDO_CONFIRMADO, id: 41, actualizado_el: 'enviada' };
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await user.click(await screen.findByRole('button', { name: 'Facturar (prueba)' }));
    api.get.mockImplementation(responder({ '/41': enviada, '/41/documentos': INVOICES.refused }));
    api.post.mockResolvedValue({ data: INVOICES.refused });
    await user.click(screen.getAllByRole('button', { name: 'Facturar (prueba)' }).at(-1));
    expect(api.post).toHaveBeenLastCalledWith(`${URL}/41/facturar`, { actualizado_el: PEDIDO.actualizado_el, total: PEDIDO.total });
    expect(await screen.findByRole('heading', { name: 'Venta N° 41' })).toBeVisible();

    api.get.mockImplementation(
      responder({ '/41': { ...PEDIDO, actualizado_el: 'abierta' }, '/41/documentos': INVOICES.refused }),
    );
    await user.click(screen.getByRole('button', { name: 'Corregir la venta' }));
    expect(await screen.findByRole('heading', { name: 'Borrador N° 41' })).toBeVisible();
    expect(campo('Cantidad', CABLE.descripcion)).toHaveValue('3');
    expect(screen.getByText(/El CUIT del receptor no figura/)).toBeVisible();
  });

  it('an invoice made by somebody else opens the sale as it is now, unless something is being typed', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await screen.findByRole('button', { name: 'Nueva venta' });
    await waitFor(() => expect(leidas(`${URL}/41/documentos`)).toBe(1));
    await user.type(campo('Cantidad', CABLE.descripcion), '0');
    expect(screen.getByText('Guardá los cambios antes de facturar.')).toBeVisible();
    const facturada = { ...PEDIDO_CONFIRMADO, id: 41, actualizado_el: 'otro' };
    api.get.mockImplementation(responder({ '/41': facturada, '/41/documentos': INVOICES.issued }));
    await llega(41);
    await waitFor(() => expect(leidas(`${URL}/41`)).toBe(2)); // when it was opened, and now
    expect(campo('Cantidad', CABLE.descripcion)).toHaveValue('30');

    // Without changes, it is shown.
    api.get.mockImplementation(responder());
    await user.click(volver());
    await user.click(screen.getByRole('button', { name: 'Descartar los cambios' }));
    await abrirBorrador(user);
    await waitFor(() => expect(campo('Cantidad', CABLE.descripcion)).toHaveValue('3'));
    api.get.mockImplementation(responder({ '/41': facturada, '/41/documentos': INVOICES.sending }));
    await llega(41);
    expect(await screen.findByRole('heading', { name: 'Venta N° 41' })).toBeVisible();
  });

  it('a reading that arrives late does not replace a newer one', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await waitFor(() => expect(leidas(`${URL}/41/documentos`)).toBe(1));
    const con = (documentos, venta) => {
      const responde = responder({ '/41/documentos': documentos });
      api.get.mockImplementation((url, ...resto) => (url === `${URL}/41` ? venta : responde(url, ...resto)));
    };
    let tarde;
    con(INVOICES.sending, new Promise((resolve) => (tarde = resolve)));
    await llega(41);
    await waitFor(() => expect(leidas(`${URL}/41`)).toBe(2));
    con(INVOICES.issued, Promise.resolve({ data: { ...PEDIDO_CONFIRMADO, id: 41, actualizado_el: 'nueva' } }));
    await llega(41);
    expect(await screen.findByRole('heading', { name: 'Venta N° 41' })).toBeVisible();
    await act(async () => tarde({ data: { ...PEDIDO, actualizado_el: 'vieja' } }));
    expect(screen.getByRole('heading', { name: 'Venta N° 41' })).toBeVisible();
  });

  it('a reading of before a save does not replace what was saved', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await waitFor(() => expect(leidas(`${URL}/41/documentos`)).toBe(1));
    let tarde;
    const responde = responder({ '/41/documentos': INVOICES.refused });
    api.get.mockImplementation((url) => (url === `${URL}/41` ? new Promise((resolve) => (tarde = resolve)) : responde(url)));
    await llega(41);
    await waitFor(() => expect(tarde).toBeDefined());
    const cantidad = campo('Cantidad', CABLE.descripcion);
    await user.clear(cantidad);
    await user.type(cantidad, '8');
    await user.click(guardar());
    await screen.findByText('Se guardó el borrador N° 41.');
    await act(async () => tarde({ data: { ...PEDIDO, actualizado_el: 'vieja' } }));
    expect(campo('Cantidad', CABLE.descripcion)).toHaveValue('8');
  });

  it('a product that is no longer in Pricing is marked and has to be removed', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '/productos/elegidos': [CABLE] }));
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    expect(screen.getByText('Ya no está en Productos: quitalo')).toBeVisible();
    await user.click(guardar());
    expect(await screen.findByRole('alert')).toHaveTextContent('Revisá las líneas marcadas.');
  });

  it('a user with a seller of their own cannot choose another', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(
      responder({ '/opciones': { ...OPCIONES, vendedor: { sm_id: 12, nombre: 'Beto Demo' }, vendedor_editable: false } }),
    );
    render(<VentaFueraPedidos />);
    await empezar(user);
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Vendedor' })).toHaveDisplayValue('Beto Demo'));
    expect(screen.getByRole('combobox', { name: 'Vendedor' })).toBeDisabled();
  });

  it('the customer just created is chosen; an inactive one is not', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await empezar(user);
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
    await user.click(screen.getByRole('button', { name: 'usar existente' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No se puede elegir Comercio Cerrado SA: Está inactivo.');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
    await user.click(screen.getByRole('button', { name: 'crear' }));
    expect(await screen.findByRole('button', { name: 'Cambiar cliente' })).toBeVisible();
  });

  it('without clientes.crear there is no button to create one', async () => {
    const user = userEvent.setup();
    permisos = ['ventas_fuera.enter_orders'];
    render(<VentaFueraPedidos />);
    await empezar(user);
    expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
  });

  it('the chat is there once the sale is saved, and reads its history again when it is saved', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await screen.findByRole('button', { name: /Abrir la venta 41/ });
    expect(chat()).toBeNull();

    await abrirBorrador(user);
    expect(chat()).toHaveTextContent('Interno: no le llega al cliente ni se manda por mail.');
    expect(await screen.findByText('¿Le confirmamos el precio?')).toBeVisible();
    const antes = leidas('/document-messages/sales_order/41');
    await user.click(guardar());
    await waitFor(() => expect(leidas('/document-messages/sales_order/41')).toBe(antes + 1));

    await user.click(screen.getByRole('button', { name: 'Nueva venta' }));
    expect(chat()).toBeNull();
  });

  it('a notice opens its sale, also an old one that is not in the list, and again later', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '/7': { ...PEDIDO, id: 7 } }));
    render(
      <>
        <Link to={`${URL}?venta=7`}>aviso</Link>
        <VentaFueraPedidos />
      </>,
      `${URL}?venta=7`,
    );
    expect(await screen.findByRole('heading', { name: 'Borrador N° 7' })).toBeVisible();
    await abrirBorrador(user);
    await user.click(screen.getByRole('link', { name: 'aviso' }));
    expect(await screen.findByRole('heading', { name: 'Borrador N° 7' })).toBeVisible();
  });

  it('a notice does not take away what is not saved, nor reads again the sale on the screen', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '/7': { ...PEDIDO, id: 7 } }));
    render(
      <>
        <Link to={`${URL}?venta=7`}>otra</Link>
        <Link to={`${URL}?venta=41`}>la misma</Link>
        <VentaFueraPedidos />
      </>,
    );
    await abrirBorrador(user);
    await user.type(campo('Cantidad', CABLE.descripcion), '0');
    await user.click(screen.getByRole('link', { name: 'la misma' }));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    await user.click(screen.getByRole('link', { name: 'otra' }));
    expect(await screen.findByRole('alertdialog', { name: 'Cambios sin guardar' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Borrador N° 41' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Descartar los cambios' }));
    expect(await screen.findByRole('heading', { name: 'Borrador N° 7' })).toBeVisible();
    expect(leidas(`${URL}/41`)).toBe(1); // only when it was opened
  });

  it('a notice that comes while a sale is being saved waits for it', async () => {
    const user = userEvent.setup();
    let terminar;
    api.put.mockReturnValue(new Promise((resolve) => (terminar = resolve)));
    api.get.mockImplementation(responder({ '/7': { ...PEDIDO, id: 7 } }));
    render(
      <>
        <Link to={`${URL}?venta=7`}>aviso</Link>
        <VentaFueraPedidos />
      </>,
    );
    await abrirBorrador(user);
    await user.click(guardar());
    await waitFor(() => expect(api.put).toHaveBeenCalled());
    await user.click(screen.getByRole('link', { name: 'aviso' }));
    expect(leidas(`${URL}/7`)).toBe(0);
    terminar({ data: PEDIDO });
    expect(await screen.findByRole('heading', { name: 'Borrador N° 7' })).toBeVisible();
  });

  it('a notice of a sale that is not theirs says so', async () => {
    api.get.mockImplementation(responder({ '/7': error(403, 'Esa venta es de otro vendedor.') }));
    render(<VentaFueraPedidos />, `${URL}?venta=7`);
    expect(await screen.findByRole('alert')).toHaveTextContent('Esa venta es de otro vendedor.');
    expect(await screen.findByRole('button', { name: /Abrir la venta 41/ })).toBeVisible();
  });

  it('a notice of a sale that was invoiced opens it as it was saved', async () => {
    render(<VentaFueraPedidos />, `${URL}?venta=40`);
    expect(await screen.findByRole('heading', { name: 'Venta N° 40' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Guardar borrador' })).toBeNull();
  });
});

describe('annulling a sale', () => {
  const ANULADA = { ...PEDIDO, estado: 'anulado', editable: false, actualizado_el: 'despues' };
  const anular = () => screen.getAllByRole('button', { name: 'Anular la venta' }).at(-1);

  it('asks for the reason once, and shows it annulled', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    expect(screen.queryByRole('button', { name: 'Anular la venta' })).toBeNull(); // a new one is only left
    await abrirBorrador(user);
    await user.click(anular());
    expect(anular()).toBeDisabled();
    await user.type(screen.getByLabelText('Motivo'), 'Se arrepintió');
    api.post.mockResolvedValue({ data: ANULADA });
    await user.click(anular());
    expect(await screen.findByText('Se anuló la venta N° 41.')).toBeVisible();
    expect(api.post).toHaveBeenLastCalledWith(`${URL}/41/anular`, { motivo: 'Se arrepintió' });
    expect(screen.getByRole('heading', { name: 'Venta N° 41' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Anular la venta' })).toBeNull();
  });

  it('a refusal stays in the window with the reason', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await user.click(anular());
    await user.type(screen.getByLabelText('Motivo'), 'Se arrepintió');
    api.post.mockRejectedValue(error(409, 'Para anularla, primero hacé la nota de crédito.'));
    await user.click(anular());
    expect(await screen.findByRole('alert')).toHaveTextContent('primero hacé la nota de crédito');
    expect(screen.getByLabelText('Motivo')).toHaveValue('Se arrepintió');
  });
});

describe('the shipping of the sale', () => {
  const linea = () => within(screen.getByText('Gastos de envío').closest('li'));
  const precio = () => linea().getByRole('textbox', { name: 'Precio con IVA del envío' });
  const enviado = () => api.put.mock.calls[0][1].lineas.at(-1);
  async function abrir(charge, cambios = {}) {
    const user = userEvent.setup();
    const venta = { ...withShipping(charge), ...cambios };
    api.get.mockImplementation(responder({ '/41': venta }));
    api.put.mockResolvedValue({ data: { ...venta, actualizado_el: 'despues' } });
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    return { user, venta };
  }

  it('is a line of its own: no quantity, no way to take it out, and nobody asks for its product', async () => {
    await abrir(CHARGE);
    expect(linea().getByText('Cordón 1 · Mediano · IVA 21 %')).toBeVisible();
    expect(linea().getByText('Precio de la tabla')).toBeVisible();
    expect(precio()).toHaveValue('8500');
    expect(linea().queryByRole('textbox', { name: /Cantidad/ })).toBeNull();
    expect(linea().queryByRole('button', { name: /Quitar/ })).toBeNull();
    const [, { params }] = api.get.mock.calls.find(([url]) => url.endsWith('/productos/elegidos'));
    expect(params.item_id).toEqual([7001, 7002]);
  });

  it('one click gives it for free, and another charges it again', async () => {
    const { user } = await abrir(CHARGE);
    await user.click(linea().getByRole('button', { name: 'Bonificar' }));
    expect(precio()).toBeDisabled();
    expect(linea().getByText(/Se bonifica al guardar. No se le cobra al cliente./)).toBeVisible();
    await waitFor(() => expect(total()).toHaveTextContent('$ 1.469,82'));
    await user.click(linea().getByRole('button', { name: 'Volver a cobrar' }));
    await waitFor(() => expect(total()).toHaveTextContent('$ 9.969,8'));
    await user.click(linea().getByRole('button', { name: 'Bonificar' }));
    await user.click(guardar());
    await waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(enviado()).toEqual({ item_id: 460, cantidad: 1, linea_id: 903, shipping: { price: null, waived: true } });
  });

  it('says who gave it for free and when', async () => {
    await abrir(WAIVED);
    expect(linea().getByText(/Bonificado por Ana Demo, .*28\/12/)).toBeVisible();
  });

  it('a typed price stays and the one of the table is one click away', async () => {
    const { user } = await abrir(TYPED);
    expect(precio()).toHaveValue('7000');
    await user.clear(precio());
    await user.type(precio(), 'x');
    expect(linea().getByText('Precio: por ejemplo 1.234,50')).toBeVisible();
    await user.clear(precio());
    await user.type(precio(), '6.500');
    await user.click(await linea().findByRole('button', { name: /Usar el de la tabla \$ 8.500,00/ }));
    expect(precio()).toHaveValue('8500');
    await user.click(guardar());
    await waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(enviado().shipping).toEqual({ price: null, waived: false });
  });

  it('stays at the end when a product is added, as it is saved', async () => {
    const { user } = await abrir(CHARGE);
    await buscar(user, 'Producto', 'demo', /Cable de red/);
    const lineas = screen.getByText('Gastos de envío').closest('ul').children;
    expect(lineas).toHaveLength(4);
    expect(lineas[3]).toHaveTextContent('Gastos de envío');
  });

  it('is not a sale on its own', async () => {
    const { user } = await abrir(CHARGE);
    for (const quitar of screen.getAllByRole('button', { name: /^Quitar / })) await user.click(quitar);
    await user.click(guardar());
    expect(screen.getByRole('alert')).toHaveTextContent('Falta elegir un producto.');
  });

  it('what was given for free says so when the sale is closed', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '/40': { ...withShipping(WAIVED), id: 40, estado: 'confirmado', editable: false } }));
    render(<VentaFueraPedidos />);
    await user.click(await screen.findByRole('button', { name: /Abrir la venta 40/ }));
    expect(await screen.findByText(/460 · 1 × .* · Bonificado/)).toBeVisible();
  });
});
