import { beforeEach, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import OrdersTab from './OrdersTab';
import api from '../../services/api';
import { answer, detailOf, ORDERS, PAYMENT_GONE, PESOS_ORDER, RECEPTIONS } from '../../test/supplierOrdersFixtures';

const permissions = vi.hoisted(() => ({ all: new Set() }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => permissions.all.has(code) }),
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const URL = '/administracion/compras-nuevas/pedidos';
const MANAGE = 'administracion.gestionar_ordenes_compra';
const APPROVE = 'administracion.aprobar_ordenes_compra';
const RATE = 'administracion.ajustar_cc_proveedor_manual';
const DELETE = 'administracion.eliminar_compras_basura';

beforeEach(() => {
  vi.clearAllMocks();
  permissions.all = new Set([MANAGE, APPROVE, RATE, DELETE]);
  api.get.mockImplementation(async (url) => ({ data: answer(url) }));
  api.post.mockResolvedValue({ data: detailOf(ORDERS[0]) });
  api.put.mockResolvedValue({ data: detailOf(ORDERS[0]) });
});

const open = async (path = '/') => {
  render(<MemoryRouter initialEntries={[path]}><OrdersTab /></MemoryRouter>);
  await screen.findByText(ORDERS[0].number);
};
const row = (id) => screen.getByText(ORDERS.find((o) => o.id === id).number).closest('tr');
const actions = (id) => within(row(id)).getAllByRole('button').map((b) => b.getAttribute('aria-label'));
const press = (name, where = screen) => userEvent.click(where.getByRole('button', { name }));
const lists = () => api.get.mock.calls.filter(([url]) => url === URL).map(([, config]) => config.params);

it('each state offers its steps', async () => {
  await open();
  expect(actions(14)).toEqual(['Ver detalle', 'Editar', 'Enviar a aprobación', 'Cancelar', 'Eliminar definitivamente']);
  expect(actions(13)).toEqual(['Ver detalle', 'Aprobar', 'Rechazar']);
  expect(actions(12)).toEqual(['Ver detalle', 'Cancelar', 'Cuenta corriente']);
  expect(actions(10)).toEqual(['Ver detalle', 'Reabrir']);
});

it('an approved one says so, and never that it is pending: its payment is in Odoo', async () => {
  await open('/?pedido=12');
  expect(within(row(12)).getByText('Aprobado')).toBeInTheDocument();
  expect(await within(await screen.findByRole('dialog')).findAllByText('Aprobado')).not.toHaveLength(0);
  expect(screen.queryByText('Pendiente')).toBeNull();
});

it('who only sees has no actions', async () => {
  permissions.all = new Set();
  await open();
  for (const { id } of ORDERS) expect(actions(id)).toEqual(['Ver detalle']);
  expect(screen.queryByRole('button', { name: 'Nuevo pedido' })).toBeNull();
});

it.each([
  ['no_enviado_a_odoo', { reason: 'El proveedor: no está en Odoo.' }, 'un problema con Odoo: El proveedor: no está en Odoo.'],
  ['sin_respuesta_de_odoo', { tried: 'enviado_a_odoo' }, 'no se sabe si llegó'],
])('who approves is told that it did not get to Odoo (%s)', async (kind, data, text) => {
  const approved = detailOf(ORDERS[1]);
  api.post.mockResolvedValue({ data: { ...approved, events: [{ ...approved.events[0], id: 999, kind, data }, ...approved.events] } });
  await open();
  await press('Aprobar', within(row(13)));
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent(`${ORDERS[1].number} quedó aprobado, pero`);
  expect(alert).toHaveTextContent(text);
});

it('the detail says why it did not get to Odoo, whatever was done after', async () => {
  const order = detailOf(PESOS_ORDER);
  const event = (id, kind, data = {}) => ({ ...order.events[0], id, kind, data });
  const events = [event(9, 'sin_respuesta_de_odoo', { tried: 'pagado' }), event(8, 'editado'), event(7, 'no_enviado_a_odoo', { reason: 'Falta el proveedor.' })];
  api.get.mockImplementation(async (url) => {
    if (url.endsWith('/odoo')) return { data: { status: 'absent', bills: [], payments: [] } };
    return { data: url.endsWith('/15') ? { ...order, events: [...events, ...order.events] } : answer(url) };
  });
  await open('/?pedido=15');
  expect(await screen.findByText(/La última vez: Falta el proveedor/)).toBeInTheDocument();
});

it('an approval that got to Odoo says nothing', async () => {
  const approved = detailOf(ORDERS[1]);
  api.post.mockResolvedValue({ data: { ...approved, events: [{ ...approved.events[0], id: 999, kind: 'enviado_a_odoo', data: {} }, ...approved.events] } });
  await open();
  await press('Aprobar', within(row(13)));
  await waitFor(() => expect(lists().length).toBeGreaterThan(1));
  expect(screen.queryByRole('alert')).toBeNull();
});

it('an approval that takes says why, and can not be pressed again even after another step', async () => {
  let answered;
  api.post.mockImplementation((url) => (url.endsWith('/aprobar') ? new Promise((done) => { answered = done; }) : Promise.resolve({ data: {} })));
  await open();
  await press('Aprobar', within(row(13)));
  await press('Reabrir', within(row(10)));
  const notice = await screen.findByRole('status', {}, { timeout: 4000 });
  expect(notice).toHaveTextContent(`Aprobando ${ORDERS[1].number} y mandándolo a Odoo`);
  expect(within(row(13)).getByRole('button', { name: 'Aprobar' })).toBeDisabled();
  expect(within(row(10)).getByRole('button', { name: 'Reabrir' })).toBeEnabled();
  answered({ data: {} });
  await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
  expect(within(row(13)).getByRole('button', { name: 'Aprobar' })).toBeEnabled();
});

it.each([
  ['the connection was lost', new Error('Network Error')],
  ['the proxy gave up waiting', { response: { status: 504, data: '<html>' } }],
])('an approval without an answer, because %s, is not told as refused', async (_, failure) => {
  await open();
  api.post.mockRejectedValueOnce(failure);
  const before = lists().length;
  await press('Aprobar', within(row(13)));
  expect(await screen.findByRole('alert')).toHaveTextContent('no se sabe si quedó hecho');
  await waitFor(() => expect(lists().length).toBeGreaterThan(before));
});

it('after a cancellation or a correction without an answer, closing reads how it was left', async () => {
  await open('/?pedido=12');
  const lost = new Error('Network Error');
  const reads = (url) => api.get.mock.calls.filter(([one]) => one === url).length;
  await press('Corregir');
  const correct = within((await screen.findAllByRole('dialog')).at(-1));
  await userEvent.type(correct.getByLabelText(/Motivo/), 'Precio');
  api.post.mockRejectedValueOnce(lost);
  await press('Crear versión corregida', correct);
  expect(await correct.findByRole('alert')).toHaveTextContent('no se sabe si quedó hecho');
  const details = reads(`${URL}/12`);
  await press('Cancelar', correct);
  await waitFor(() => expect(reads(`${URL}/12`)).toBe(details + 1));

  await press('Cancelar', within(row(12)));
  const cancel = within(screen.getByRole('dialog', { name: 'Cancelar pedido aprobado' }));
  await userEvent.type(cancel.getByLabelText('Motivo'), 'No va');
  api.post.mockRejectedValueOnce(lost);
  await press('Confirmar', cancel);
  expect(await cancel.findByRole('alert')).toHaveTextContent('no se sabe si quedó hecho');
  const before = reads(URL);
  await press('Volver', cancel);
  await waitFor(() => expect(reads(URL)).toBe(before + 1));
});

it('the cancelled ones are left out until they are asked for', async () => {
  await open();
  expect(lists()).toEqual([{ exclude_status: 'cancelado', page: 1, page_size: 50 }]);
  await userEvent.selectOptions(screen.getByLabelText('Filtrar por estado'), 'cancelado');
  await waitFor(() => expect(lists().at(-1)).toEqual({ status: 'cancelado', page: 1, page_size: 50 }));
});

const manyPages = (count) =>
  api.get.mockImplementation(async (url, config) => {
    if (url !== URL) return { data: answer(url) };
    const items = config.params.page > Math.ceil(count.total / 50) ? [] : ORDERS;
    return { data: { items, total: count.total } };
  });

it('a filter goes back to the first page from another one', async () => {
  manyPages({ total: 120 });
  await open();
  await press('Página siguiente');
  await waitFor(() => expect(lists().at(-1).page).toBe(2));
  await userEvent.selectOptions(screen.getByLabelText('Filtrar por estado'), 'borrador');
  await waitFor(() => expect(lists().at(-1)).toMatchObject({ status: 'borrador', page: 1 }));
});

it('when the last page is left empty it goes to the one before, not to "no orders"', async () => {
  const count = { total: 51 };
  manyPages(count);
  await open();
  await press('Página siguiente');
  await waitFor(() => expect(lists().at(-1).page).toBe(2));
  count.total = 50;
  await press('Aprobar', within(row(13)));
  await waitFor(() => expect(lists().at(-1).page).toBe(1));
  expect(await screen.findByText(ORDERS[0].number)).toBeInTheDocument();
});

it('a product search that fails can be repeated', async () => {
  await open();
  await press('Nuevo pedido');
  const works = api.get.getMockImplementation();
  api.get.mockRejectedValue(new Error('down'));
  await userEvent.type(screen.getByLabelText('Agregar producto'), 'teclado');
  const again = await screen.findByRole('button', { name: 'Reintentar' });
  api.get.mockImplementation(works);
  await userEvent.click(again);
  expect(await screen.findByRole('button', { name: /Teclado de prueba/ })).toBeInTheDocument();
});

it.each([
  ['Cantidad de Mouse de prueba', '8', { quantity: 8, warehouse_id: 1 }],
  ['Depósito de Mouse de prueba', '2', { quantity: 5, warehouse_id: 2 }],
])('a correction sends the products when it changes %s', async (label, value, expected) => {
  await open('/?pedido=12');
  await userEvent.click(await screen.findByRole('button', { name: 'Corregir' }));
  const dialog = screen.getByRole('dialog', { name: `Corregir pedido ${ORDERS[2].number}` });
  const field = within(dialog).getByLabelText(label);
  if (field.tagName === 'SELECT') await userEvent.selectOptions(field, value);
  else {
    await userEvent.clear(field);
    await userEvent.type(field, value);
  }
  await userEvent.type(within(dialog).getByLabelText('Motivo de la corrección *'), 'Me equivoqué');
  await press('Crear versión corregida', within(dialog));
  expect(api.post.mock.calls[0][1].lines[2]).toMatchObject(expected);
});

it('the files of an order are its own, not of today\'s Compras', async () => {
  await open('/?pedido=12');
  expect(await screen.findByText('Presupuesto demo.pdf')).toBeInTheDocument();
  const file = new File(['%PDF-1.4'], 'Factura demo.pdf', { type: 'application/pdf' });
  await userEvent.upload(screen.getByLabelText('Subir adjuntos').querySelector('input'), file);
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(`${URL}/12/adjuntos`, expect.any(FormData), expect.anything()));
  await press('Eliminar adjunto');
  expect(api.delete).toHaveBeenCalledWith('/administracion/compras-nuevas/adjuntos/1');
  expect(api.get.mock.calls.filter(([url]) => url.startsWith('/administracion/compras/'))).toEqual([]);
});

it('who only sees the orders can open their files, not add nor delete them', async () => {
  permissions.all = new Set();
  await open('/?pedido=12');
  expect(await screen.findByRole('button', { name: 'Descargar archivo' })).toBeInTheDocument();
  expect(screen.queryByLabelText('Subir adjuntos')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Eliminar adjunto' })).toBeNull();
});

it('a list that fails says so and is not shown as empty', async () => {
  api.get.mockImplementation(async (url) => {
    if (url === URL) throw new Error('down');
    return { data: answer(url) };
  });
  render(<MemoryRouter><OrdersTab /></MemoryRouter>);
  expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron leer los pedidos');
  expect(screen.queryByText(/No hay pedidos/)).toBeNull();
});

it('approving runs its step and reads the list again; a refusal is shown', async () => {
  await open();
  await press('Aprobar', within(row(13)));
  expect(api.post).toHaveBeenCalledWith(`${URL}/13/aprobar`, {});
  await waitFor(() => expect(lists()).toHaveLength(2));
  api.post.mockRejectedValue({ response: { data: { error: { message: 'El pedido ya está aprobado' } } } });
  await press('Aprobar', within(row(13)));
  expect(await screen.findByRole('alert')).toHaveTextContent('El pedido ya está aprobado');
});

it('rejecting asks what to do and why', async () => {
  await open();
  await press('Rechazar', within(row(13)));
  const dialog = screen.getByRole('dialog', { name: 'Rechazar pedido' });
  await press('Confirmar', within(dialog));
  expect(api.post).not.toHaveBeenCalled();
  await userEvent.selectOptions(within(dialog).getByLabelText('Acción'), 'cancelar_definitivo');
  await userEvent.type(within(dialog).getByLabelText('Motivo'), 'Está caro');
  await press('Confirmar', within(dialog));
  expect(api.post).toHaveBeenCalledWith(`${URL}/13/rechazar`, { action: 'cancelar_definitivo', reason: 'Está caro' });
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('a new order is made with its products, and the total is never sent', async () => {
  await open();
  await press('Nuevo pedido');
  const dialog = screen.getByRole('dialog', { name: 'Nuevo pedido' });
  const field = (name) => within(dialog).getByLabelText(name);
  await userEvent.selectOptions(field('Empresa *'), 'Empresa Demo');
  await userEvent.selectOptions(field('Proveedor *'), 'Proveedor de Prueba 1');
  await press('Crear pedido', within(dialog));
  expect(within(dialog).getByRole('alert')).toHaveTextContent('Agregá al menos un producto');
  await userEvent.selectOptions(field('Moneda *'), 'USD');
  await userEvent.type(field('Agregar producto'), 'teclado');
  await userEvent.click(await within(dialog).findByRole('button', { name: /Teclado de prueba/ }));
  await userEvent.clear(field('Cantidad de Teclado de prueba'));
  await userEvent.type(field('Cantidad de Teclado de prueba'), '2');
  await userEvent.type(field('Costo de Teclado de prueba'), '10.5');
  expect(within(dialog).getByText('US$25,41')).toBeInTheDocument(); // 21 and its 21 %
  await press('Crear pedido', within(dialog));
  expect(api.post).toHaveBeenCalledWith(URL, {
    company_id: 1,
    supplier_id: 900000001,
    currency: 'USD',
    exchange_rate: null,
    lines: [{ item_id: 900000003, warehouse_id: 1, quantity: 2, unit_cost: '10.5', discount: '0' }],
    payment_terms: null,
    payment_date: null,
    needs_pickup: false,
    invoice_number: null,
    invoice_documents: null,
    order_documents: null,
    notes: null,
  });
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('a draft is edited with what it had', async () => {
  await open();
  await press('Editar', within(row(14)));
  const dialog = await screen.findByRole('dialog', { name: `Editar pedido ${ORDERS[0].number}` });
  expect(within(dialog).getByLabelText('Cantidad de Mouse de prueba')).toHaveValue(5);
  await press('Quitar Mouse de prueba', within(dialog));
  await press('Guardar cambios', within(dialog));
  const [url, sent] = api.put.mock.calls[0];
  expect(url).toBe(`${URL}/14`);
  expect(sent).toMatchObject({ exchange_rate: '1450', supplier_id: 900000001, notes: 'Pasa a buscarlo Ana' });
  expect(sent.lines).toHaveLength(2);
});

it('the detail of an approved one: products, the payment from Odoo, printing and correcting', async () => {
  await open('/?pedido=12');
  const dialog = await screen.findByRole('dialog', { name: `Pedido ${ORDERS[2].number}` });
  expect(await within(dialog).findByText('Productos (3)')).toBeInTheDocument();
  expect(await within(dialog).findByText('En dólares todavía no se manda a Odoo.')).toBeInTheDocument();
  expect(within(dialog).getByText('US$763,05')).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: 'Imprimir' })).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: 'Corregir' })).toBeInTheDocument();
});

it.each(['aprobado', 'en_cuenta_corriente'])('in %s the invoice and the payments are there', async (status) => {
  const works = api.get.getMockImplementation();
  api.get.mockImplementation(async (url) => (url === `${URL}/15` ? { data: detailOf({ ...PESOS_ORDER, status }) } : works(url)));
  await open('/?pedido=15');
  expect(await screen.findByText('Factura A 00001-00000023')).toBeInTheDocument();
});

it('one not approved never asks Odoo', async () => {
  await open('/?pedido=14');
  expect(await screen.findByText('La factura y los pagos se cargan con el pedido aprobado.')).toBeInTheDocument();
  expect(api.get.mock.calls.filter(([url]) => url.endsWith('/odoo'))).toEqual([]);
});

it('only an approved one is printed or corrected', async () => {
  await open('/?pedido=14');
  const dialog = await screen.findByRole('dialog', { name: `Pedido ${ORDERS[0].number}` });
  await within(dialog).findByText('Productos (3)');
  expect(within(dialog).queryByRole('button', { name: 'Imprimir' })).toBeNull();
  expect(within(dialog).queryByRole('button', { name: 'Corregir' })).toBeNull();
});

it('prints a sheet for the supplier, without the notes nor who made it', async () => {
  const print = vi.spyOn(window, 'print').mockImplementation(() => {});
  await open('/?pedido=12');
  await userEvent.click(await screen.findByRole('button', { name: 'Imprimir' }));
  expect(print).toHaveBeenCalledTimes(1);
  const sheet = document.querySelector('[data-print-sheet]');
  for (const text of ['Orden de compra', ORDERS[2].number, 'Demo SA', '30-00000000-7', 'Proveedor de Prueba 1', 'US$763,05']) {
    expect(sheet).toHaveTextContent(text);
  }
  expect(sheet).not.toHaveTextContent('Ana');
  window.dispatchEvent(new Event('afterprint'));
  await waitFor(() => expect(document.querySelector('[data-print-sheet]')).toBeNull());
});

it('dollars approved without a rate: it is loaded afterwards, with a reason', async () => {
  await open('/?pedido=11');
  await userEvent.click(await screen.findByRole('button', { name: 'Editar TC' }));
  await userEvent.type(screen.getByLabelText('Nuevo TC (ARS/USD)'), '1450.5');
  await press('Fijar TC');
  expect(api.put).not.toHaveBeenCalled(); // the reason is missing
  await userEvent.type(screen.getByLabelText('Motivo *'), 'Faltaba');
  await press('Fijar TC');
  expect(api.put).toHaveBeenCalledWith(`${URL}/11/tipo-cambio`, { exchange_rate: '1450.5', reason: 'Faltaba' });
});

it('the rate asks for its own permission', async () => {
  permissions.all = new Set([MANAGE, APPROVE]);
  await open('/?pedido=11');
  await screen.findByText('Productos (3)');
  expect(screen.queryByRole('button', { name: 'Editar TC' })).toBeNull();
});

it('correcting says when it has to be approved again, and sends the products only if they changed', async () => {
  await open('/?pedido=12');
  await userEvent.click(await screen.findByRole('button', { name: 'Corregir' }));
  const dialog = screen.getByRole('dialog', { name: `Corregir pedido ${ORDERS[2].number}` });
  api.post.mockResolvedValue({ data: detailOf({ ...ORDERS[0], id: 13 }) });
  await userEvent.type(within(dialog).getByLabelText('Motivo de la corrección *'), 'Me equivoqué');
  expect(within(dialog).getByText(/sigue aprobado/i)).toBeInTheDocument();
  const warehouse = within(dialog).getByLabelText('Depósito de Mouse de prueba');
  const before = warehouse.value;
  const other = [...warehouse.options].map((o) => o.value).find((value) => value && value !== before);
  await userEvent.selectOptions(warehouse, other);
  expect(within(dialog).getByText(/Si cambió el IVA de alguno, cambia el total/)).toBeInTheDocument();
  await userEvent.selectOptions(warehouse, before);
  expect(within(dialog).queryByText(/Si cambió el IVA/)).toBeNull();
  await userEvent.clear(within(dialog).getByLabelText('Cantidad de Mouse de prueba'));
  await userEvent.type(within(dialog).getByLabelText('Cantidad de Mouse de prueba'), '8');
  expect(within(dialog).getByText(/hay que aprobarlo de nuevo/i)).toBeInTheDocument();
  await userEvent.clear(within(dialog).getByLabelText('Cantidad de Mouse de prueba'));
  await userEvent.type(within(dialog).getByLabelText('Cantidad de Mouse de prueba'), '5');
  await press('Crear versión corregida', within(dialog));
  const [url, sent] = api.post.mock.calls[0];
  expect(url).toBe(`${URL}/12/corregir`);
  expect(sent).not.toHaveProperty('lines');
  expect(sent.reason).toBe('Me equivoqué');
  // The one that takes its place is opened.
  expect(await screen.findByRole('dialog', { name: `Pedido ${ORDERS[1].number}` })).toBeInTheDocument();
});

const openReceptions = async (path = '/') => {
  api.get.mockImplementation(async (url) => ({ data: url === URL ? { items: RECEPTIONS, total: 6 } : answer(url) }));
  render(<MemoryRouter initialEntries={[path]}><OrdersTab /></MemoryRouter>);
  return (await screen.findByText(RECEPTIONS[0].number)).closest('table');
};
const receptionRow = (id) => screen.getByText(RECEPTIONS.find((o) => o.id === id).number).closest('tr');

it('shows the process of each one, and undoes cuenta corriente only while nothing arrived', async () => {
  await openReceptions();
  const process = { 28: 'Por recibir', 27: 'Recibiendo', 26: 'Recibido', 25: 'Faltantes', 24: 'Faltantes con resolución', 23: 'Controlado' };
  for (const [id, text] of Object.entries(process)) {
    expect(within(receptionRow(Number(id))).getByText(text)).toBeInTheDocument();
    expect(within(receptionRow(Number(id))).queryByRole('button', { name: 'Revertir cuenta corriente' }) !== null).toBe(id === '28');
  }
  await press('Revertir cuenta corriente');
  await userEvent.type(screen.getByLabelText('Motivo'), 'Se paga antes');
  await press('Confirmar');
  expect(api.post).toHaveBeenCalledWith(`${URL}/28/cuenta-corriente/revertir`, { reason: 'Se paga antes' });
});

it('cuenta corriente is confirmed first', async () => {
  await open();
  await press('Cuenta corriente', within(row(12)));
  const dialog = screen.getByRole('dialog', { name: `Marcar cuenta corriente — #${ORDERS[2].number}` });
  expect(within(dialog).getByText('El pago quedará diferido. El pedido pasará a depósito como cuenta corriente.')).toBeInTheDocument();
  expect(api.post).not.toHaveBeenCalled();
  api.post.mockRejectedValueOnce({ response: { data: { detail: 'Ya no está aprobado' } } });
  await press('Confirmar', within(dialog));
  expect(await within(dialog).findByText('Ya no está aprobado')).toBeInTheDocument();
  await press('Confirmar', within(dialog));
  expect(api.post).toHaveBeenLastCalledWith(`${URL}/12/cuenta-corriente`, {});
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('deleting for good asks for a reason and a word', async () => {
  api.delete.mockResolvedValue({ data: {} });
  await open();
  await press('Eliminar definitivamente', within(row(14)));
  const dialog = screen.getByRole('dialog');
  const confirm = within(dialog).getByRole('button', { name: /Eliminar definitivamente/ });
  expect(confirm).toBeDisabled();
  const [reason, word] = within(dialog).getAllByRole('textbox');
  await userEvent.type(reason, 'Cargado dos veces');
  expect(confirm).toBeDisabled();
  await userEvent.type(word, dialog.querySelector('code, [class*=challengeWord]').textContent.trim());
  await userEvent.click(confirm);
  expect(api.delete).toHaveBeenCalledWith(`${URL}/14`, { data: { reason: 'Cargado dos veces' } });
});

it('who manages answers what is missing, in the order', async () => {
  await openReceptions('/?pedido=25');
  await userEvent.type(await screen.findByLabelText(/Resolución de faltantes/), 'Los manda el jueves');
  await press('Resolver faltantes');
  expect(api.post).toHaveBeenCalledWith(`${URL}/25/recepcion/resolver-faltantes`, { text: 'Los manda el jueves' });
});

it('an answer that was saved is not reported as lost if the order cannot be read again', async () => {
  await openReceptions('/?pedido=25');
  await userEvent.type(await screen.findByLabelText(/Resolución de faltantes/), 'Los manda el jueves');
  api.get.mockRejectedValue(new Error('timeout'));
  await press('Resolver faltantes');
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Resolver faltantes' })).toBeNull());
  expect(screen.queryByText('No se pudo guardar la resolución.')).toBeNull();
});

it('an order with something received is not corrected', async () => {
  await openReceptions('/?pedido=26');
  expect(await screen.findByRole('button', { name: 'Imprimir' })).toBeInTheDocument();
  for (const name of ['Corregir', 'Editar fecha de pago', 'Resolver faltantes']) expect(screen.queryByRole('button', { name })).toBeNull();
});

it.each([
  'No se pudo leer Odoo. Probá de nuevo en un rato.',
  'No tenés una clave de Odoo activa. Pedile a sistemas que te la habilite: en Odoo todo se hace a tu nombre.',
])('when it is not known what is paid the orders are seen, and it says why: %s', async (why) => {
  const notice = `${why} Mientras tanto, no se sabe qué pedidos están pagados.`;
  await open();
  expect(screen.queryByText(notice)).toBeNull();
  cleanup();
  const items = ORDERS.map((o) => ({ ...o, payment_unknown: o.id === 12 ? why : null }));
  api.get.mockImplementation(async (url) => ({ data: answer(url, items) }));
  render(<MemoryRouter><OrdersTab /></MemoryRouter>);
  expect(await screen.findByText(notice)).toBeInTheDocument();
  expect(row(12)).toBeInTheDocument();
});

it('one that arrived in part and lost its payment says so, and can go on in cuenta corriente', async () => {
  await openReceptions();
  const stopped = receptionRow(22);
  expect(within(stopped).getByText('Recibiendo')).toBeInTheDocument();
  expect(within(stopped).getByText('Se anuló el pago')).toBeInTheDocument();
  expect(within(stopped).queryByRole('button', { name: /Cancelar/ })).toBeNull();
  await userEvent.click(within(stopped).getByRole('button', { name: /Cuenta corriente/ }));
  await press('Confirmar');
  expect(api.post).toHaveBeenCalledWith(`${URL}/22/cuenta-corriente`, {});
  cleanup();
  await openReceptions('/?pedido=22');
  expect(await screen.findByText(`Recibiendo. ${PAYMENT_GONE}`)).toBeInTheDocument();
});
