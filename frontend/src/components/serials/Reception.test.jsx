import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import { balances, order } from '../../test/serialsFixtures';
import TabRecepcionDeposito from '../compras/TabRecepcionDeposito';

const allowed = vi.hoisted(() => ({ denied: new Set() }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (code) => !allowed.denied.has(code) }) }));

const BASE = '/administracion/compras/pedidos';
let saldos;
let listed;
const onSerials = vi.fn();

beforeEach(() => {
  vi.clearAllMocks();
  allowed.denied.clear();
  saldos = balances();
  listed = order();
  api.get.mockImplementation(async (url) => {
    if (url === BASE) return { data: { items: [listed], total: 1 } };
    if (url === `${BASE}/7/recepcion/saldos`) return { data: saldos };
    return { data: [] };
  });
  api.post.mockResolvedValue({ data: {} });
});

const open = async () => {
  render(<TabRecepcionDeposito onSerials={onSerials} />);
  await userEvent.click(await screen.findByRole('button', { name: /#P-1204/, expanded: false }));
  await screen.findByText('Mouse inalámbrico demo');
};
const row = (name) => within(screen.getByText(name).closest('tr'));
const count = async (name, n) => userEvent.type(screen.getByRole('spinbutton', { name: `Recibidas de ${name}` }), String(n));
const posted = () => api.post.mock.calls.at(-1);

describe('The reception of a purchase whose serials are loaded here', () => {
  it('says how many arrived, how many miss their serial and how many are in stock', async () => {
    await open();
    expect(row('Teclado demo negro').getByText('Faltan 2 de 20')).toBeInTheDocument();
    expect(row('Teclado demo negro').getByText('No lleva')).toBeInTheDocument();
    expect(row('Teclado demo negro').getAllByRole('cell').at(-1)).toHaveTextContent('18');
    expect(row('Monitor demo 24" IPS').getByText('Llegaron 6 de 6')).toBeInTheDocument();
    expect(row('Monitor demo 24" IPS').getByRole('button', { name: /Faltan 4 de 6/ })).toBeInTheDocument();
    expect(row('Monitor demo 24" IPS').getAllByRole('cell').at(-1)).toHaveTextContent('2');
    expect(row('Disco demo 480 GB').getByText('3 de 3')).toBeInTheDocument();
    expect(row('Memoria demo 8 GB').getByText('Sin contar')).toBeInTheDocument();
    expect(screen.getByText('Llegaron 4 unidades sin serie')).toBeInTheDocument();

    await count('Memoria demo 8 GB', 4);
    expect(row('Memoria demo 8 GB').getByRole('button', { name: /Seriar 4/ })).toBeInTheDocument();
    expect(screen.getByText(/^4 de Monitor demo 24" IPS y 4 de Memoria demo 8 GB\. No se venden/)).toBeInTheDocument();
  });

  it('the EAN of a box takes to its line, and another one is refused', async () => {
    await open();
    const box = screen.getByLabelText('EAN de una caja');
    await userEvent.type(box, 'mou-demo-w{Enter}');
    expect(screen.getByText('Es el que se pidió: Mouse inalámbrico demo')).toBeInTheDocument();
    expect(screen.getByRole('spinbutton', { name: 'Recibidas de Mouse inalámbrico demo' })).toHaveFocus();
    await userEvent.type(box, 'DIS-DEMO-480{Enter}');
    expect(screen.getByText('Ya están contadas todas.')).toBeInTheDocument();
    await userEvent.type(box, '779{Enter}');
    expect(screen.getByText('779 no está en esta compra')).toBeInTheDocument();
  });

  it('is not controlled with serials to load: it is saved to go on later', async () => {
    await open();
    await userEvent.click(screen.getByRole('button', { name: 'Marcar todo' }));
    expect(screen.getByRole('button', { name: 'Marcar como controlado' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Guardar y seguir después' }));
    expect(posted()).toEqual([
      `${BASE}/7/recepcion/ingresos`,
      { lineas: [{ pod_id: 1, cantidad_recibida: 50 }, { pod_id: 2, cantidad_recibida: 2 }, { pod_id: 4, cantidad_recibida: 4 }], keep_open: true },
    ]);
    expect(await screen.findByText('Guardado. Podés seguir después.')).toBeInTheDocument();
  });

  it('what is missing can be said with serials to load and nothing new to count', async () => {
    await open();
    await userEvent.type(screen.getByLabelText(/Texto de faltantes/), 'Faltan mouses');
    await userEvent.click(screen.getByRole('button', { name: 'Marcar con faltantes' }));
    expect(posted()[1]).toEqual({ lineas: [], faltantes_texto: 'Faltan mouses' });
  });

  it('what was already said missing is said again only with something new to count', async () => {
    listed = order({ estado: 'con_faltantes' });
    saldos = balances({ estado: 'con_faltantes' });
    await open();
    expect(screen.getByRole('button', { name: 'Marcar con faltantes' })).toBeDisabled();
    await count('Memoria demo 8 GB', 4);
    expect(screen.getByRole('button', { name: 'Marcar con faltantes' })).toBeEnabled();
  });

  it('going to load the serials saves the count first, and stays if it could not', async () => {
    await open();
    await userEvent.click(screen.getByRole('button', { name: /Faltan 4 de 6/ }));
    expect(api.post).not.toHaveBeenCalled(); // nothing new to save
    expect(onSerials).toHaveBeenCalledWith(7);

    onSerials.mockClear();
    api.post.mockRejectedValueOnce({ response: { data: { detail: 'No se pudo' } } });
    await count('Memoria demo 8 GB', 4);
    await userEvent.click(screen.getByRole('button', { name: /Seriar 4/ }));
    expect(await screen.findByText('No se pudo')).toBeInTheDocument();
    expect(onSerials).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: /Seriar 4/ }));
    await waitFor(() => expect(onSerials).toHaveBeenCalledWith(7));
    expect(posted()[1]).toEqual({ lineas: [{ pod_id: 4, cantidad_recibida: 4 }], keep_open: true });
  });

  it('undoes the control with all its serials, saying before how many', async () => {
    await open();
    await userEvent.click(screen.getByRole('button', { name: 'Deshacer el control y sacar las series' }));
    expect(screen.getByText('Salen 5 series de 2 productos.')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    saldos = balances({ serials: { on: true, loaded: 6, products: 2 } });
    api.post.mockRejectedValueOnce({ response: { data: { detail: 'Las series de esta compra cambiaron' } } });
    await userEvent.click(screen.getByRole('button', { name: 'Sacar las 5 series' }));
    // Somebody loaded another one meanwhile: it says so and reads the purchase again.
    expect(await screen.findByText('Las series de esta compra cambiaron')).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: 'Deshacer el control y sacar las series' }));
    await userEvent.click(screen.getByRole('button', { name: 'Sacar las 6 series' }));
    expect(posted()).toEqual([`${BASE}/7/recepcion/undo-control-with-serials`, { serials: 6 }]);
    await waitFor(() => expect(screen.queryByText('Salen 6 series de 2 productos.')).toBeNull());
  });

  it('without the permission it says who can', async () => {
    allowed.denied.add('deposito.undo_control_with_serials');
    allowed.denied.add('deposito.load_serials');
    await open();
    expect(screen.getByText(/lo puede hacer un\s+administrador/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Deshacer el control/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Faltan 4 de 6/ })).toBeNull();
  });

  it('a count without serials yet is undone as always', async () => {
    saldos = balances({ serials: { on: true, loaded: 0, products: 0 } });
    await open();
    await userEvent.click(screen.getByRole('button', { name: 'Revertir control' }));
    expect(posted()[0]).toBe(`${BASE}/7/recepcion/revertir-control`);
  });

  it('turned off, the screen is the one of always', async () => {
    saldos = balances({ serials: null });
    await open();
    expect(screen.getByRole('columnheader', { name: 'Saldo' })).toBeInTheDocument();
    expect(screen.queryByText('Contá lo que llegó')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Guardar y seguir después' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Revertir control' })).toBeNull();
  });
});
