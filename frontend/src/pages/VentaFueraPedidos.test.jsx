/** CRM → Venta por fuera (odoo-migracion-plan P5): what is entered is what is saved, and nothing is lost or guessed. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import VentaFueraPedidos from './VentaFueraPedidos';
import api from '../services/api';
import { CABLE, LISTA, OPCIONES, PEDIDO, responder } from '../test/ventaFueraPedidosFixtures';

let permisos;
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => permisos.includes(codigo) }),
}));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
// The customer window has its own tests: here, only what it hands over.
vi.mock('../components/clientes/ClienteAltaModal', () => ({
  default: ({ onCreated, onElegido }) => (
    <div role="dialog" aria-label="Nuevo cliente">
      <button onClick={() => onCreated({ cust_id: 501 })}>crear</button>
      <button onClick={() => onElegido({ cust_id: 502 })}>usar existente</button>
    </div>
  ),
}));

const URL = '/ventas-fuera-pedidos';
const guardar = () => screen.getByRole('button', { name: 'Guardar borrador' });
const error = (status, message) => Object.assign(new Error(message), { response: { status, data: { error: { message } } } });

beforeEach(() => {
  vi.clearAllMocks();
  permisos = ['ventas_fuera.enter_orders', 'clientes.crear'];
  api.get.mockImplementation(responder());
  api.post.mockResolvedValue({ data: { ...PEDIDO, id: 42 } });
  api.put.mockResolvedValue({ data: { ...PEDIDO, actualizado_el: 'despues' } });
});

async function buscar(user, campo, texto, resultado) {
  await user.type(screen.getByRole('searchbox', { name: campo }), texto);
  const lista = await screen.findByRole('list', { name: `Resultados: ${campo}` });
  await user.click(within(lista).getByRole('button', { name: resultado }));
}

async function abrirBorrador(user) {
  await user.click(await screen.findByRole('button', { name: /Abrir la venta 41/ }));
  await screen.findByRole('heading', { name: 'Borrador N° 41' });
}

describe('Venta por fuera', () => {
  it('enters a sale: customer, seller, a price of Tienda and a typed one', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await buscar(user, 'Cliente', 'comercio', /Comercio Demo SA/);
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Vendedor' }), 'Ana Demo');
    await buscar(user, 'Producto', 'demo', /Cable de red/);
    await buscar(user, 'Producto', 'demo', /Mouse/);

    const precio = screen.getByRole('textbox', { name: `Precio sin IVA de ${CABLE.descripcion}` });
    expect(precio).toHaveValue(''); // which price is the normal one is not decided: none is put
    await user.click(screen.getByRole('button', { name: `Usar Gremio en ${CABLE.descripcion}` }));
    expect(precio).toHaveValue('1278');
    await user.click(screen.getByRole('button', { name: `Usar Sugerido en ${CABLE.descripcion}` }));
    expect(precio).toHaveValue('1384,5');
    await user.clear(precio);
    await user.type(precio, '100,50');
    const cantidad = screen.getByRole('textbox', { name: `Cantidad de ${CABLE.descripcion}` });
    await user.clear(cantidad);
    await user.type(cantidad, '3');
    expect(screen.getByRole('button', { name: /Usar Gremio en Mouse/ })).toBeDisabled();
    expect(screen.getByText('Falta completar 1 línea: no está en el total.')).toBeVisible();
    await user.type(screen.getByRole('textbox', { name: /Precio sin IVA de Mouse/ }), '1.000');
    expect(screen.queryByText(/Falta completar/)).toBeNull();

    expect(screen.getByText('Total').parentElement).toHaveTextContent('$ 1.469,82');
    expect(screen.getByText('IVA 21 %', { selector: 'dt' }).parentElement).toHaveTextContent('$ 63,32');
    await user.click(guardar());
    expect(await screen.findByRole('status')).toHaveTextContent('Se guardó el borrador N° 42.');
    expect(api.post).toHaveBeenCalledExactlyOnceWith(URL, {
      pricing_cust_id: 501,
      sm_id: 11,
      lineas: [
        { item_id: 7001, cantidad: 3, precio_neto: '100.50' },
        { item_id: 7002, cantidad: 1, precio_neto: '1000.00' },
      ],
    });

    // Saved again, it is the same one.
    await user.click(guardar());
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(`${URL}/42`, expect.anything()));
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('rounds a price of more than two decimals before multiplying, and shows the one it uses', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await user.click(screen.getByRole('button', { name: /Quitar Mouse/ }));
    const cantidad = screen.getByRole('textbox', { name: `Cantidad de ${CABLE.descripcion}` });
    const precio = screen.getByRole('textbox', { name: `Precio sin IVA de ${CABLE.descripcion}` });
    await user.clear(cantidad);
    await user.type(cantidad, '10000');
    await user.clear(precio);
    await user.type(precio, '82,644628');
    expect(screen.getByText('Total').parentElement).toHaveTextContent('$ 999.944,00');
    await user.tab();
    expect(precio).toHaveValue('82,64');
    await user.click(guardar());
    await screen.findByText('Se guardó el borrador N° 41.');
    expect(api.put.mock.calls[0][1].lineas).toEqual([{ item_id: 7001, cantidad: 10000, precio_neto: '82.64' }]);
  });

  it('shows what cannot be chosen, with the reason', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await user.type(screen.getByRole('searchbox', { name: 'Cliente' }), 'comercio');
    expect(await screen.findByRole('button', { name: /Comercio Viejo.*Falta pasarlo a Odoo/ })).toBeDisabled();
    await user.type(screen.getByRole('searchbox', { name: 'Producto' }), 'demo');
    expect(await screen.findByRole('button', { name: /Teclado demo.*Falta pasarlo a Odoo/ })).toBeDisabled();
  });

  it('says what is missing and saves nothing', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await user.click(guardar());
    expect(await screen.findByRole('alert')).toHaveTextContent('Falta elegir el cliente, el vendedor, un producto.');
    await abrirBorrador(user);
    const precio = screen.getByRole('textbox', { name: /Precio sin IVA de Mouse/ });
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
    expect(api.post).not.toHaveBeenCalled();
    expect(api.put).not.toHaveBeenCalled();
  });

  it('opens a draft again and sends which version it had read', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    expect(screen.getByRole('combobox', { name: 'Vendedor' })).toHaveDisplayValue('Ana Demo');
    expect(screen.getByRole('textbox', { name: `Precio sin IVA de ${CABLE.descripcion}` })).toHaveValue('100,5');
    await user.click(screen.getByRole('button', { name: /Quitar Mouse/ }));
    await user.click(guardar());
    await screen.findByText('Se guardó el borrador N° 41.');
    expect(api.put).toHaveBeenCalledWith(`${URL}/41`, {
      pricing_cust_id: 501,
      sm_id: 11,
      lineas: [{ item_id: 7001, cantidad: 3, precio_neto: '100.50' }],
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
    expect(screen.getByRole('textbox', { name: /Precio sin IVA de Mouse/ })).toHaveValue('1000');
  });

  it('asks before losing changes', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await buscar(user, 'Producto', 'demo', /Mouse/);
    await user.click(await screen.findByRole('button', { name: /Abrir la venta 41/ }));
    const aviso = screen.getByRole('alertdialog');
    await user.click(within(aviso).getByRole('button', { name: 'Seguir con esta venta' }));
    expect(screen.getByRole('heading', { name: 'Venta nueva' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Nueva venta' }));
    await user.click(screen.getByRole('button', { name: 'Descartar los cambios' }));
    expect(screen.queryByRole('textbox', { name: /Mouse/ })).toBeNull();
  });

  it('no other sale is opened while one is being saved: its number would go to the wrong one', async () => {
    const user = userEvent.setup();
    let responderGuardado;
    api.put.mockReturnValue(new Promise((resolve) => (responderGuardado = resolve)));
    render(<VentaFueraPedidos />);
    await abrirBorrador(user);
    await user.click(guardar());
    expect(screen.getByRole('button', { name: 'Nueva venta' })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Abrir la venta 41/ })).toBeDisabled();
    responderGuardado({ data: PEDIDO });
    await screen.findByText('Se guardó el borrador N° 41.');
    expect(screen.getByRole('button', { name: 'Nueva venta' })).toBeEnabled();
  });

  it('the sellers that could not be read can be asked again without losing the sale', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '/opciones': error(500, 'Sin vendedores') }));
    render(<VentaFueraPedidos />);
    await buscar(user, 'Producto', 'demo', /Mouse/);
    expect(screen.getByRole('alert')).toHaveTextContent('Sin vendedores');
    api.get.mockImplementation(responder());
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Vendedor' })).toBeEnabled());
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('textbox', { name: /Cantidad de Mouse/ })).toBeVisible();
  });

  it('a sale that is not a draft is not opened', async () => {
    render(<VentaFueraPedidos />);
    expect(await screen.findByRole('button', { name: /Abrir la venta 40/ })).toBeDisabled();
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
    api.get.mockImplementation(
      responder({ '/opciones': { ...OPCIONES, vendedor: { sm_id: 12, nombre: 'Beto Demo' }, vendedor_editable: false } }),
    );
    render(<VentaFueraPedidos />);
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Vendedor' })).toHaveDisplayValue('Beto Demo'));
    expect(screen.getByRole('combobox', { name: 'Vendedor' })).toBeDisabled();
  });

  it('the customer just created is chosen; one without its record is not', async () => {
    const user = userEvent.setup();
    render(<VentaFueraPedidos />);
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
    await user.click(screen.getByRole('button', { name: 'usar existente' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No se puede elegir Comercio Viejo SRL: Falta pasarlo a Odoo.');
    await user.click(screen.getByRole('button', { name: 'Crear cliente' }));
    await user.click(screen.getByRole('button', { name: 'crear' }));
    expect(await screen.findByRole('button', { name: 'Cambiar cliente' })).toBeVisible();
  });

  it('without clientes.crear there is no button to create one', () => {
    permisos = ['ventas_fuera.enter_orders'];
    render(<VentaFueraPedidos />);
    expect(screen.queryByRole('button', { name: 'Crear cliente' })).toBeNull();
  });

  it('a list that could not be read can be asked again', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '': error(500, 'No anduvo') }));
    render(<VentaFueraPedidos />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No anduvo');
    api.get.mockImplementation(responder({ '': { ...LISTA, total: 250 } }));
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await screen.findByText('Se ven las últimas 2 de 250.')).toBeVisible();
  });
});
