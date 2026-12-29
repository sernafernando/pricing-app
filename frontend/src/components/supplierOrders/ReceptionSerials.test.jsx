import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ReceptionOrder from './ReceptionOrder';
import api from '../../services/api';
import { RECEPTIONS, withSerials } from '../../test/supplierOrdersFixtures';

const permissions = vi.hoisted(() => ({ denied: new Set() }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => !permissions.denied.has(code) }),
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const AT = '/administracion/compras-nuevas/pedidos/26/recepcion';
const onSerials = vi.fn();
let reception;

beforeEach(() => {
  vi.clearAllMocks();
  permissions.denied.clear();
  api.get.mockImplementation(async (url) => ({ data: url === AT ? reception : [] }));
  api.post.mockImplementation(async () => ({ data: reception }));
});

const press = (name) => userEvent.click(screen.getByRole('button', { name }));
const row = (name) => within(screen.getByText(name).closest('tr'));
const type = async (name, value) => {
  const field = screen.getByLabelText(`Recibidas de ${name}`);
  await userEvent.clear(field);
  await userEvent.type(field, value);
};
const open = async (now) => {
  reception = now;
  const order = { ...RECEPTIONS.find((o) => o.id === 26), reception: now.reception };
  render(<ReceptionOrder order={order} onChanged={() => {}} onCopied={() => {}} onSerials={onSerials} />);
  await userEvent.click(screen.getByRole('button', { expanded: false }));
  await screen.findByText('Mouse de prueba');
};

it('says which serials are missing, and saves what was counted before going to load them', async () => {
  await open(withSerials([4, 0, 0], [1, 0, null]));
  expect(row('Monitor de prueba 24"').getByRole('button', { name: /Faltan 3 de 4/ })).toBeInTheDocument();
  expect(row('Monitor de prueba 24"').getAllByRole('cell').at(-1)).toHaveTextContent('1');
  expect(row('Mouse de prueba').getByText('No lleva')).toBeInTheDocument();
  await type('Memoria de prueba 8 GB', '4');
  expect(screen.getByText('Llegaron 7 unidades sin serie')).toBeInTheDocument();
  await userEvent.click(row('Memoria de prueba 8 GB').getByRole('button', { name: /Seriar 4/ }));
  expect(api.post).toHaveBeenCalledWith(`${AT}/conteos`, { lines: [{ line_id: 2, quantity: 4, already: 0 }], keep_open: true });
  expect(onSerials).toHaveBeenCalledWith('N26');
});

it('if the count is not saved, it stays', async () => {
  await open(withSerials([4, 0, 0], [1, 0, null]));
  await type('Memoria de prueba 8 GB', '4');
  api.post.mockRejectedValueOnce(new Error('timeout'));
  await userEvent.click(row('Memoria de prueba 8 GB').getByRole('button', { name: /Seriar 4/ }));
  expect(onSerials).not.toHaveBeenCalled();
});

it('with all of it here and serials to load, it is saved but not controlled', async () => {
  await open(withSerials([0, 0, 0], [0, 0, null]));
  await press('Marcar todo');
  expect(screen.getByRole('button', { name: 'Marcar como controlado' })).toBeDisabled();
  await press('Guardar y seguir después');
  expect(api.post.mock.calls[0][1]).toMatchObject({ keep_open: true });
});

it('who can not load serials reads how many are missing', async () => {
  permissions.denied.add('deposito.load_serials');
  await open(withSerials([4, 0, 0], [1, 0, null]));
  expect(row('Monitor de prueba 24"').getByText('Faltan 3 de 4')).toBeInTheDocument();
  expect(row('Monitor de prueba 24"').queryByRole('button')).toBeNull();
});

it('undoes the count with all its serials, saying how many come out', async () => {
  await open(withSerials([6, 4, 5], [6, 4, null], { reception: 'controlado' }));
  await press('Deshacer el control y sacar las series');
  expect(screen.getByText('Salen 10 series de 2 productos.')).toBeInTheDocument();
  api.post.mockRejectedValueOnce({ response: { data: { detail: 'No se tocó nada: A está en la venta N° 9.' } } });
  await press('Sacar las 10 series');
  expect(api.post).toHaveBeenCalledWith(`${AT}/undo-control-with-serials`, { serials: 10 });
  expect(await screen.findByText('No se tocó nada: A está en la venta N° 9.')).toBeInTheDocument();
  expect(screen.queryByText('Salen 10 series de 2 productos.')).toBeNull();
});

it('without that permission it says who can, and the plain undo is not offered', async () => {
  permissions.denied.add('deposito.undo_control_with_serials');
  await open(withSerials([4, 0, 0], [1, 0, null]));
  expect(screen.getByText(/Esta compra tiene 1 serie cargada/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Deshacer el control/ })).toBeNull();
});

it('with serials off nothing changes', async () => {
  await open({ ...withSerials([4, 0, 0], [null, null, null]), serials: null });
  expect(screen.queryByText('Serie')).toBeNull();
  expect(screen.getByRole('button', { name: 'Deshacer el control' })).toBeInTheDocument();
  await press('Marcar todo');
  expect(screen.getByRole('button', { name: 'Guardar y seguir después' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Marcar como controlado' })).toBeEnabled();
});
