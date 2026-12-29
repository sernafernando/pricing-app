import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ReceptionTab from './ReceptionTab';
import TrashTab from './TrashTab';
import api from '../../services/api';
import { answer, ORDERS, PAYMENT_GONE, receptionOf, RECEPTIONS } from '../../test/supplierOrdersFixtures';

const permissions = vi.hoisted(() => ({ all: new Set() }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => permissions.all.has(code) }),
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

const URL = '/administracion/compras-nuevas/pedidos';
const ORDER = RECEPTIONS[0];
const numberOf = (id) => RECEPTIONS.find((o) => o.id === id).number;
const press = (name) => userEvent.click(screen.getByRole('button', { name }));
const lists = () => api.get.mock.calls.filter(([url]) => url === URL).map(([, config]) => config.params);
const type = async (label, text) => {
  await userEvent.clear(screen.getByLabelText(label));
  await userEvent.type(screen.getByLabelText(label), text);
};

beforeEach(() => {
  vi.clearAllMocks();
  permissions.all = new Set(['administracion.ver_ordenes_compra', 'administracion.gestionar_ordenes_compra']);
  api.get.mockImplementation(async (url, config) => ({ data: answer(url, ORDERS, config?.params) }));
  api.post.mockImplementation(async (url) => ({ data: receptionOf(Number(url.match(/pedidos\/(\d+)/)[1])) }));
});

const open = async (tab, id) => {
  render(<ReceptionTab />);
  if (tab) await userEvent.click(screen.getByRole('tab', { name: tab }));
  await userEvent.click(await screen.findByRole('button', { name: new RegExp(numberOf(id)) , expanded: false }));
  await screen.findByText('Mouse de prueba');
};

it('without an Odoo key the ones on account are received, and it says why the paid ones are not there', async () => {
  const why = 'No tenés una clave de Odoo activa. Pedile a sistemas que te la habilite: en Odoo todo se hace a tu nombre.';
  let items = [ORDER];
  api.get.mockImplementation(async (url, config) => ({
    data: config?.params?.process === 'por_recibir' ? { items, total: items.length, notice: why } : answer(url, ORDERS, config?.params),
  }));
  const { unmount } = render(<ReceptionTab />);
  expect(await screen.findByText(`Los pedidos pagados no se pueden mostrar. ${why}`)).toBeInTheDocument();
  expect(screen.getByText(`#${ORDER.number}`)).toBeInTheDocument();
  await userEvent.click(screen.getByRole('tab', { name: 'Sin controlar' }));
  await waitFor(() => expect(screen.queryByText(/clave de Odoo/)).toBeNull());
  unmount();
  items = [];
  render(<ReceptionTab />);
  await screen.findByText(/clave de Odoo/);
  expect(screen.queryByText(/no hay pedidos/i)).toBeNull(); // there may be some
});

it('one that began to arrive says in its row why the rest can not be received, when it is not known if it is paid', async () => {
  const why = 'No tenés una clave de Odoo activa.';
  const begun = { ...RECEPTIONS.find((o) => o.id === 22), arrival_stopped: null, payment_unknown: why };
  api.get.mockImplementation(async (url) => ({ data: url === URL ? { items: [begun, ORDER], total: 2, notice: null } : answer(url) }));
  render(<ReceptionTab />);
  expect(await screen.findAllByText(`No se sabe si este pedido está pagado, y sin eso no se puede recibir lo que falta. ${why}`)).toHaveLength(1);
});

it('with its payment undone, what arrived is seen and can be undone, and the rest is not received', async () => {
  await open(null, 22);
  expect(screen.getByText(PAYMENT_GONE)).toBeInTheDocument();
  expect(screen.queryByText(/Cargá y guardá/)).toBeNull();
  for (const name of ['Guardar esta recepción', 'Marcar pedido como recibido completo']) expect(screen.getByRole('button', { name })).toBeDisabled();
  screen.getAllByRole('textbox', { name: /de prueba/ }).forEach((input) => expect(input).toBeDisabled());
  await press(`Deshacer recibido del pedido #${numberOf(22)}`);
  expect(api.post).toHaveBeenCalledWith(`${URL}/22/recepcion/deshacer-recibido`, {});
});

it('each tab asks for its step, and cuenta corriente can be left out', async () => {
  render(<ReceptionTab />);
  await screen.findByText(`#${numberOf(28)}`);
  expect(lists()).toEqual([{ process: 'por_recibir', page_size: 200 }]);
  await userEvent.click(screen.getByLabelText('Incluir cuenta corriente'));
  await waitFor(() => expect(lists().at(-1)).toEqual({ process: 'por_recibir', exclude_status: 'en_cuenta_corriente', page_size: 200 }));
  for (const [tab, process] of [['Sin controlar', 'recibido'], ['Con faltantes', 'faltantes_sin_res'], ['Faltantes con resolución', 'faltantes_con_res'], ['Controlados', 'controlado']]) {
    await userEvent.click(screen.getByRole('tab', { name: tab }));
    await waitFor(() => expect(lists().at(-1)).toEqual({ process, page_size: 200 }));
  }
  await userEvent.type(screen.getByLabelText('Producto / EAN'), '2900900000001');
  await waitFor(() => expect(lists().at(-1)).toMatchObject({ product: '2900900000001' }));
});

it('saves what arrived now, offered as all that is pending', async () => {
  await open(null, 27);
  expect(screen.getByLabelText('A recibir ahora Monitor de prueba 24"')).toHaveValue('2');
  expect(screen.getByLabelText('A recibir ahora Mouse de prueba')).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Marcar pedido como recibido completo' })).toBeDisabled();
  await type('A recibir ahora Monitor de prueba 24"', '3');
  expect(screen.getByRole('button', { name: 'Guardar esta recepción' })).toBeDisabled(); // more than what is pending
  await type('A recibir ahora Monitor de prueba 24"', '1');
  await press('Guardar esta recepción');
  expect(api.post).toHaveBeenCalledWith(`${URL}/27/recepcion/arribos`, { lines: [{ line_id: 1, quantity: 1, already: 4 }] });
  await waitFor(() => expect(lists()).toHaveLength(2));
});

it('one that did not begin to arrive is received whole in one step', async () => {
  await open(null, 28);
  await press('Marcar pedido como recibido completo');
  expect(api.post).toHaveBeenCalledWith(`${URL}/28/recepcion/recibido`, {});
});

it('counts: the EAN goes to its line, and it is controlled only with all of it', async () => {
  await open('Sin controlar', 26);
  await userEvent.type(screen.getByLabelText('Contá lo que llegó'), '2900900000003{Enter}');
  expect(screen.getByLabelText('Recibidas de Mouse de prueba')).toHaveFocus();
  await userEvent.type(screen.getByLabelText('Contá lo que llegó'), '123{Enter}');
  expect(screen.getByText('123 no es de este pedido')).toBeInTheDocument();
  expect(screen.getByText('Ya contadas: 4')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Marcar como controlado' })).toBeDisabled();
  await press('Marcar todo');
  expect(screen.getByRole('button', { name: 'Marcar con faltantes' })).toBeDisabled();
  await press('Marcar como controlado');
  const lines = [{ line_id: 1, quantity: 2, already: 4 }, { line_id: 2, quantity: 4, already: 0 }, { line_id: 3, quantity: 5, already: 0 }];
  expect(api.post).toHaveBeenCalledWith(`${URL}/26/recepcion/conteos`, { lines });
});

it('with some missing it says what, and who follows it', async () => {
  await open('Sin controlar', 26);
  await type('Recibidas de Memoria de prueba 8 GB', '3');
  expect(screen.getByRole('button', { name: 'Marcar con faltantes' })).toBeDisabled();
  await userEvent.type(screen.getByLabelText(/Texto de faltantes/), 'Falta una memoria');
  await userEvent.selectOptions(screen.getByLabelText('Responsable de faltantes'), '8');
  await userEvent.type(screen.getByLabelText('Observaciones (opcional)'), 'Caja golpeada');
  await press('Marcar con faltantes');
  expect(api.post).toHaveBeenCalledWith(`${URL}/26/recepcion/conteos`, {
    lines: [{ line_id: 2, quantity: 3, already: 0 }], missing_text: 'Falta una memoria', responsible_id: 8, notes: 'Caja golpeada',
  });
});

it('a count is saved to go on later', async () => {
  await open('Sin controlar', 26);
  await userEvent.type(screen.getByLabelText(/Texto de faltantes/), 'Falta una caja');
  await type('Recibidas de Mouse de prueba', '2');
  const now = receptionOf(26);
  now.lines[2].counted = 2;
  api.post.mockResolvedValueOnce({ data: now });
  await press('Guardar y seguir después');
  expect(api.post).toHaveBeenCalledWith(`${URL}/26/recepcion/conteos`, { lines: [{ line_id: 3, quantity: 2, already: 0 }], keep_open: true });
  await waitFor(() => expect(screen.getByLabelText('Recibidas de Mouse de prueba')).toHaveValue('0'));
  expect(screen.getByLabelText(/Texto de faltantes/)).toHaveValue('Falta una caja');
});

it('what the server refuses is said, and the units are read again', async () => {
  await open('Sin controlar', 26);
  const reads = () => api.get.mock.calls.filter(([url]) => url === `${URL}/26/recepcion`).length;
  expect(reads()).toBe(1);
  api.post.mockRejectedValueOnce({ response: { data: { detail: 'Mouse de prueba: se pidieron 5, ya hay 5' } } });
  await type('Recibidas de Mouse de prueba', '2');
  await press('Guardar y seguir después');
  expect(await screen.findByText('Mouse de prueba: se pidieron 5, ya hay 5')).toBeInTheDocument();
  expect(reads()).toBe(2);
});

it('units whose answer was lost are not offered again', async () => {
  await open(null, 27);
  const now = receptionOf(27);
  now.lines[0].arrived = 6;
  api.post.mockRejectedValueOnce(new Error('timeout'));
  api.get.mockResolvedValueOnce({ data: now });
  await press('Guardar esta recepción');
  await waitFor(() => expect(screen.getByLabelText('A recibir ahora Monitor de prueba 24"')).toHaveValue('0'));
  expect(screen.getByRole('button', { name: 'Marcar pedido como recibido completo' })).toBeEnabled();
});

it('undoes a part that arrived by mistake', async () => {
  render(<ReceptionTab />);
  await userEvent.click(await screen.findByRole('button', { name: `Deshacer recibido del pedido #${numberOf(27)}` }));
  expect(api.post).toHaveBeenLastCalledWith(`${URL}/27/recepcion/deshacer-recibido`, {});
  expect(screen.queryByRole('button', { name: `Deshacer recibido del pedido #${numberOf(28)}` })).toBeNull();
});

it('undoes the arrival or the count, each in its step', async () => {
  render(<ReceptionTab />);
  await userEvent.click(screen.getByRole('tab', { name: 'Sin controlar' }));
  await userEvent.click(await screen.findByRole('button', { name: `Deshacer recibido del pedido #${numberOf(26)}` }));
  expect(api.post).toHaveBeenLastCalledWith(`${URL}/26/recepcion/deshacer-recibido`, {});
  await userEvent.click(screen.getByRole('tab', { name: 'Controlados' }));
  await userEvent.click(await screen.findByRole('button', { name: `Revertir control del pedido #${numberOf(23)}` }));
  expect(api.post).toHaveBeenLastCalledWith(`${URL}/23/recepcion/revertir-control`, {});
});

it('Depósito reads what is missing and what was answered', async () => {
  await open('Faltantes con resolución', 24);
  expect(screen.getByText(/Faltan 2 monitores/)).toBeInTheDocument();
  expect(screen.getByText(/Los manda el jueves/)).toBeInTheDocument();
});

it('who only receives is not offered the files, that ask for the permission of purchases', async () => {
  permissions.all = new Set();
  await open('Sin controlar', 26);
  expect(screen.queryByRole('button', { name: /Documentos/ })).toBeNull();
  expect(screen.queryByText('Foto de control (opcional)')).toBeNull();
});

it('the trash shows what each order was', async () => {
  render(<TrashTab />);
  expect(await screen.findByText('Cargado dos veces')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Ver cómo era N-01-2026-00009' }));
  const dialog = await screen.findByRole('dialog', { name: 'Pedido eliminado N-01-2026-00009' });
  expect(await within(dialog).findByText(/Una nota/)).toBeInTheDocument();
});
