import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import OrderMoney from './OrderMoney';
import { today } from './orderFields';
import api from '../../services/api';
import { IN_ODOO, NEW_IN_ODOO, SOURCES } from '../../test/supplierOrdersFixtures';

const permissions = vi.hoisted(() => ({ all: new Set() }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => permissions.all.has(code) }),
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const URL = '/administracion/compras-nuevas/pedidos/15';
const MANAGE = 'administracion.gestionar_ordenes_compra';
const PAY = 'administracion.ejecutar_pagos';
const fails = (status, message) => ({ response: { status, data: { error: { message } } } });
const onChanged = vi.fn();
let inOdoo;

beforeEach(() => {
  vi.clearAllMocks();
  permissions.all = new Set([MANAGE, PAY]);
  inOdoo = NEW_IN_ODOO;
  api.get.mockImplementation(async (url) => ({ data: url.endsWith('/fuentes-de-fondos') ? SOURCES : inOdoo }));
  api.post.mockResolvedValue({ data: IN_ODOO });
});

const open = async (text) => {
  render(<OrderMoney orderId={15} number="N-DEMO" onChanged={onChanged} />);
  await screen.findByText(text);
};
const press = (name, where = screen) => userEvent.click(where.getByRole('button', { name }));
const buttons = () => screen.queryAllByRole('button').map((b) => b.getAttribute('aria-label') ?? b.textContent.trim());

it('shows what Odoo has, and what can be done with it', async () => {
  inOdoo = IN_ODOO;
  await open('$440.200,00 de $640.200,00');
  expect(screen.getByText('Factura A 00001-00000023')).toBeInTheDocument();
  expect(screen.getByText('Pago desde Banco Demo (anulado)')).toBeInTheDocument();
  expect(buttons()).toEqual(['Anular factura 00001-00000023', 'Anular pago 2', 'Registrar pago']);
});

it.each([
  [[], []],
  [[MANAGE], ['Cargar factura']],
  [[PAY], ['Registrar pago']],
])('with %j it offers %j', async (granted, offered) => {
  permissions.all = new Set(granted);
  await open('P00015');
  expect(buttons()).toEqual(offered);
});

it('a paid one is not paid again', async () => {
  inOdoo = { ...IN_ODOO, owed: '0.00', paid: true };
  await open('Nada, está pagado');
  expect(buttons()).not.toContain('Registrar pago');
});

it('the invoice is entered with its number and date', async () => {
  await open('P00015');
  await press('Cargar factura');
  await userEvent.type(screen.getByLabelText('N° de factura A'), '1-23');
  await press('Cargar factura');
  expect(api.post).toHaveBeenCalledWith(`${URL}/factura`, { number: '1-23', date: today() });
  expect(await screen.findByText('Factura A 00001-00000023')).toBeInTheDocument();
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('a payment says which one of the order it is, and proposes what is owed', async () => {
  inOdoo = IN_ODOO;
  await open('P00015');
  await press('Registrar pago');
  const dialog = within(screen.getByRole('dialog', { name: 'Registrar pago: N-DEMO' }));
  expect(await dialog.findByRole('option', { name: /Banco sin cuenta/ })).toBeDisabled();
  await userEvent.selectOptions(dialog.getByLabelText('Fuente de fondos *'), '46');
  await press('Confirmar pago', dialog);
  const sent = { position: 3, source_id: 46, amount: '440200.00', date: today() };
  expect(api.post).toHaveBeenCalledWith(`${URL}/pagos`, sent);
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('pressing again after a lost answer asks for the same payment, never for the next one', async () => {
  await open('P00015');
  await press('Registrar pago');
  await userEvent.selectOptions(await screen.findByLabelText('Fuente de fondos *'), '46');
  api.post.mockRejectedValueOnce(fails(503, 'Odoo no contestó'));
  inOdoo = { ...IN_ODOO, payments: [{ ...IN_ODOO.payments[1], position: 1 }] }; // it was made
  await press('Confirmar pago');
  expect(await screen.findByRole('alert')).toHaveTextContent('Odoo no contestó');
  await press('Confirmar pago');
  expect(api.post.mock.calls.map(([, body]) => body.position)).toEqual([1, 1]);
});

it('closing after a lost answer reads Odoo again', async () => {
  await open('P00015');
  await press('Registrar pago');
  await userEvent.selectOptions(await screen.findByLabelText('Fuente de fondos *'), '46');
  api.post.mockRejectedValueOnce(fails(503, 'Odoo no contestó'));
  inOdoo = IN_ODOO;
  await press('Confirmar pago');
  await screen.findByRole('alert');
  await press('Cancelar');
  expect(await screen.findByText('Pago desde Caja Demo')).toBeInTheDocument();
  expect(onChanged).toHaveBeenCalled();
});

it.each([
  ['Anular factura 00001-00000023', '/factura/anular', { number: '00001-00000023', reason: 'Mal cargada' }],
  ['Anular pago 2', '/pagos/2/anular', { reason: 'Mal cargada' }],
])('%s asks for a reason', async (button, path, sent) => {
  inOdoo = IN_ODOO;
  await open('P00015');
  await press(button);
  await userEvent.type(screen.getByLabelText('Motivo'), 'Mal cargada');
  await press('Confirmar');
  expect(api.post).toHaveBeenCalledWith(`${URL}${path}`, sent);
});

it('one that did not get to Odoo can be sent', async () => {
  inOdoo = { status: 'absent', bills: [], payments: [] };
  api.post.mockResolvedValue({ data: NEW_IN_ODOO });
  await open('Todavía no está en Odoo.');
  await press('Enviar a Odoo');
  expect(api.post).toHaveBeenCalledWith(`${URL}/odoo`, undefined);
  expect(await screen.findByText('P00015')).toBeInTheDocument();
});

it('one that did not get there when it was approved says why, and can be sent', async () => {
  inOdoo = { status: 'absent', bills: [], payments: [] };
  render(<OrderMoney orderId={15} number="N-DEMO" notSent="No tenés una clave de Odoo activa." onChanged={onChanged} />);
  expect(await screen.findByText(/Qué pasó al aprobarlo: No tenés una clave de Odoo activa/)).toBeInTheDocument();
  expect(buttons()).toEqual(['Enviar a Odoo']);
});

it('if the sending fails it says why, and reading again finds it', async () => {
  inOdoo = { status: 'absent', bills: [], payments: [] };
  await open('Todavía no está en Odoo.');
  api.post.mockRejectedValueOnce(fails(503, 'Odoo no contestó'));
  inOdoo = NEW_IN_ODOO;
  await press('Enviar a Odoo');
  expect(await screen.findByRole('alert')).toHaveTextContent('Odoo no contestó');
  expect(onChanged).toHaveBeenCalledTimes(1);
  await press('Leer de nuevo');
  expect(await screen.findByText('P00015')).toBeInTheDocument();
});

it('while Odoo is read again there is nothing to press', async () => {
  await open('P00015');
  await press('Registrar pago');
  api.get.mockReturnValue(new Promise(() => {}));
  await press('Cancelar');
  expect(buttons()).toEqual([]);
});

it('the cajas and banks that could not be read are read again, without losing what was typed', async () => {
  await open('P00015');
  api.get.mockRejectedValueOnce(fails(503, 'No se pudo leer Odoo.'));
  await press('Registrar pago');
  await userEvent.clear(screen.getByLabelText('Monto *'));
  await userEvent.type(screen.getByLabelText('Monto *'), '100');
  await press('Leer de nuevo');
  expect(await screen.findByLabelText('Fuente de fondos *')).toBeEnabled();
  expect(screen.getByLabelText('Monto *')).toHaveValue(100);
});

it.each([
  ['off', 'La conexión con Odoo no está configurada.'],
  ['dollars', 'En dólares todavía no se manda a Odoo.'],
])('%s says so, with nothing to press', async (status, text) => {
  inOdoo = { status, bills: [], payments: [] };
  await open(text);
  expect(buttons()).toEqual([]);
});

it('if Odoo can not be read it never says it is paid, and it can be read again', async () => {
  api.get.mockRejectedValueOnce(fails(503, 'Odoo no contestó'));
  await open(/Odoo no contestó/);
  expect(screen.queryByText(/pagado/)).toBeNull();
  await press('Leer de nuevo');
  expect(await screen.findByText('P00015')).toBeInTheDocument();
});

it('one whose cancellation was left halfway says so, and it is cancelled again', async () => {
  inOdoo = { ...NEW_IN_ODOO, status: 'cancelled' };
  await open(/la cancelación quedó por la mitad/);
  await press('Cancelar pedido');
  await userEvent.type(screen.getByLabelText('Motivo'), 'No va');
  await press('Confirmar');
  expect(api.post).toHaveBeenCalledWith(`${URL}/cancelar`, { reason: 'No va' });
  expect(onChanged).toHaveBeenCalledTimes(1);
});

it('a payment without an answer is not told as refused', async () => {
  await open('P00015');
  await press('Registrar pago');
  await userEvent.selectOptions(await screen.findByLabelText('Fuente de fondos *'), '46');
  api.post.mockRejectedValueOnce(new Error('Network Error'));
  await press('Confirmar pago');
  expect(await screen.findByRole('alert')).toHaveTextContent('no se sabe si quedó hecho');
});
