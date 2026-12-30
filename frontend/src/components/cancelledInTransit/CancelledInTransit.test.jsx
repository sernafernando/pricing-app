/** «Canceladas en viaje»: what each reading offers, what is sent, and who sees what. */
import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import CancelledInTransit from './CancelledInTransit';
import { demoApi } from './demo';

const allowed = { mark: true };
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tieneAlgunPermiso: () => allowed.mark }) }));

const URL = '/cancelled-in-transit';
const button = (name) => screen.getByRole('button', { name });
const press = (name) => userEvent.click(button(name));
const sent = (path) => api.post.mock.calls.filter(([url]) => url === `${URL}${path}`).map(([, data]) => data);
const asked = () => api.get.mock.calls.at(-1)[1].params;

async function open() {
  render(<CancelledInTransit />);
  await screen.findByText('49000000101');
}
async function scan(code) {
  await userEvent.type(screen.getByLabelText('Etiqueta, serie o EAN'), `${code}{Enter}`);
}

beforeEach(() => {
  vi.clearAllMocks();
  allowed.mark = true;
  api.get.mockImplementation(demoApi.get);
  api.post.mockImplementation(demoApi.post);
});

it('shows the messenger, the serial and how long each one has been out', async () => {
  await open();
  const row = screen.getByText('49000000103').closest('tr');
  expect(within(row).getByText('Mensajería Norte')).toBeVisible();
  expect(within(row).getByText('Ahora asignado a Mensajería Oeste')).toBeVisible();
  expect(within(row).getByText('DEMO-CM-000104')).toBeVisible();
  expect(within(row).getByText('8 días')).toBeVisible();
  expect(within(row).getByText('28/01 17:58')).toBeVisible();
  expect(screen.getAllByText('Sin confirmar')).toHaveLength(1);
  expect(button('¿Extraviado?')).toBeVisible();
});

it('a label records at once, and what is read next checks that parcel', async () => {
  await open();
  await scan('49000000102');
  expect(await screen.findByText('Volvió el envío 49000000102')).toBeVisible();
  await scan('DEMO-RT-000101');
  await waitFor(() => expect(sent('/scan')).toHaveLength(2));
  expect(sent('/scan')).toEqual([
    { code: '49000000102', current: null },
    { code: 'DEMO-RT-000101', current: '49000000102' },
  ]);
  expect(screen.getByLabelText('Etiqueta, serie o EAN')).toHaveValue('');
});

it('an EAN asks which sale, by messenger, and sends which one was chosen among how many', async () => {
  await open();
  await scan('7790000000101');
  const status = await screen.findByRole('status');
  await within(status).findByText(/en 2 envíos cancelados/);
  await userEvent.selectOptions(within(status).getByLabelText('Quién lo trajo'), 'Mensajería Oeste');
  expect(within(status).queryByText(/envío 49000000101/)).toBeNull();
  await userEvent.click(within(status).getByText(/envío 49000000104/));
  expect(sent('/49000000104/return')).toEqual([{ method: 'ean', code_read: '7790000000101', chosen_among: 2 }]);
});

it('another serial is only recorded when the person says so', async () => {
  await open();
  await scan('DEMO-NB-000777');
  await screen.findByText(/Es otra unidad/);
  expect(sent('/49000000102/return')).toEqual([]);
  await press('Volvió con otra serie');
  expect(sent('/49000000102/return')).toEqual([
    { method: 'serial', code_read: 'DEMO-NB-000777', serial: 'DEMO-NB-000777', condition: 'other_serial' },
  ]);
});

it.each([
  ['DEMO-CM-000103', 'Volvió 1 sola', '/49000000103/return', { method: 'by_hand', condition: 'incomplete' }],
  ['49000000200', 'Marcar Retornado igual', '/49000000200/return', { method: 'typed', code_read: '49000000200' }],
  ['49000000091', 'Deshacer aquella lectura', '/49000000091/undo', { kind: 'returned' }],
  ['7790000000199', 'Anotarlo sin envío', '/loose', { code: '7790000000199' }],
  ['7790000000101', 'No sé cuál es: anotarlo sin envío', '/loose', { code: '7790000000101' }],
])('%s offers "%s"', async (code, name, path, data) => {
  await open();
  await scan(code);
  await userEvent.click(await screen.findByRole('button', { name }));
  expect(sent(path)).toEqual([data]);
});

it('how it came is told after the reading', async () => {
  await open();
  await scan('49000000102');
  await userEvent.click(await screen.findByRole('button', { name: 'Vino vacía, rota o incompleta' }));
  await userEvent.selectOptions(screen.getByLabelText('Estado'), 'Producto roto o golpeado');
  await userEvent.type(screen.getByLabelText('Contalo'), 'Golpeada');
  await press('Guardar');
  expect(sent('/49000000102/return')).toEqual([{ condition: 'broken', note: 'Golpeada' }]);
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('a failed reading is said and nothing is taken as recorded', async () => {
  await open();
  api.post.mockRejectedValue({ response: { data: { error: { message: 'Otra persona lo marcó recién.' } } } });
  await scan('49000000102');
  expect(await screen.findByText('No se anotó')).toBeVisible();
  expect(screen.getByText('Otra persona lo marcó recién.')).toBeVisible();
});

it('nothing can be read: it is looked for by hand, or written down without a parcel', async () => {
  await open();
  await press('No se lee nada');
  await userEvent.type(screen.getByLabelText(/Qué sabés del paquete/), 'auricular');
  await userEvent.click(await within(screen.getByRole('dialog')).findByLabelText(/MAN_DEMO_106/));
  await press('Volvió éste');
  expect(sent('/MAN_DEMO_106/return')).toEqual([{ method: 'by_hand', note: '' }]);
  await press('No se lee nada');
  await userEvent.click(screen.getByLabelText(/No lo encuentro/));
  expect(button('Anotarlo sin envío')).toBeDisabled();
  await userEvent.type(screen.getByLabelText('Qué es'), 'Caja negra');
  await press('Anotarlo sin envío');
  expect(sent('/loose')).toEqual([{ code: null, note: 'Caja negra' }]);
});

it('marks one as lost, and what the server refuses stays written', async () => {
  await open();
  await press('¿Extraviado?');
  await userEvent.type(screen.getByLabelText('Nota (opcional)'), 'No aparece');
  api.post.mockRejectedValueOnce({ response: { data: { error: { message: 'Ya volvió.' } } } });
  const save = within(screen.getByRole('dialog')).getByRole('button', { name: 'Extraviado' });
  await userEvent.click(save);
  expect(await screen.findByText('Ya volvió.')).toBeVisible();
  expect(screen.getByLabelText('Nota (opcional)')).toHaveValue('No aparece');
  await userEvent.click(save);
  expect(sent('/lost').at(-1)).toEqual({ shipping_ids: ['49000000101'], note: 'No aparece' });
});

it('marks several lost ones as invoiced to the messenger', async () => {
  await open();
  await press('Extraviados (7)');
  expect(await screen.findByText(/Mensajería Norte, 2 envíos \(3 unidades\)/)).toBeVisible();
  await userEvent.click(screen.getByLabelText('Elegir 49000000083'));
  await userEvent.click(screen.getByLabelText('Elegir 49000000084'));
  await press('Facturado a la mensajería');
  expect(sent('/charge')).toEqual([{ shipping_ids: ['49000000083', '49000000084'], kind: 'invoiced', on: true }]);
  await waitFor(() => expect(screen.queryByText('2 elegidos')).toBeNull());
});

it('one that turned up after it was invoiced says so and is settled there', async () => {
  await open();
  await press('Volvieron (7)');
  const row = (await screen.findByText('49000000097')).closest('tr');
  expect(within(row).getByText('Ya estaba facturado a la mensajería: a arreglar')).toBeVisible();
  expect(within(row).getByText('Estuvo extraviado desde el 01/02 10:00')).toBeVisible();
  await userEvent.click(within(row).getByRole('button', { name: 'Quitar Facturado' }));
  expect(sent('/charge')).toEqual([{ shipping_ids: ['49000000097'], kind: 'invoiced', on: false }]);
  await userEvent.click(screen.getByLabelText(/A arreglar con la mensajería/));
  await waitFor(() => expect(asked()).toMatchObject({ view: 'back', to_settle: true }));
});

it('the filters are asked to the server', async () => {
  await open();
  await userEvent.selectOptions(screen.getByLabelText('Salida'), 'Salida: solo sin confirmar');
  await waitFor(() => expect(asked()).toEqual({ view: 'waiting', search: '', unsure: true }));
  await userEvent.selectOptions(screen.getByLabelText('Mensajería'), 'Sin mensajería cargada');
  await waitFor(() => expect(asked()).toMatchObject({ unsure: true, carrier_id: '0' }));
  await press(/Hace 7 días o más/);
  await waitFor(() => expect(asked()).toMatchObject({ view: 'waiting', late: true }));
  expect(asked().unsure).toBeUndefined();
});

it('the old ones are only to look at', async () => {
  await open();
  await userEvent.click(screen.getByLabelText('Ver viejas'));
  expect(await screen.findByText('49000000071')).toBeVisible();
  expect(screen.getByText('Solo para consultar')).toBeVisible();
  expect(within(screen.getByRole('table')).queryByRole('button')).toBeNull();
  expect(screen.queryByText('15 días')).toBeNull();
});

it('without a parcel, only the search is asked, and it is in sight', async () => {
  await open();
  await userEvent.selectOptions(screen.getByLabelText('Mensajería'), 'Mensajería Sur');
  await press('Sin identificar (1)');
  await screen.findByText('DEMO-MS-000555');
  expect(asked()).toEqual({ view: 'loose', search: '' });
  await userEvent.type(screen.getByPlaceholderText('Buscar código, producto o nota...'), 'teclado');
  await waitFor(() => expect(asked()).toEqual({ view: 'loose', search: 'teclado' }));
  await waitFor(() => expect(screen.queryByText('DEMO-MS-000555')).toBeNull());
});

it('something without a parcel is given its own', async () => {
  await open();
  await press('Sin identificar (1)');
  await userEvent.click(await screen.findByRole('button', { name: 'Elegir su envío' }));
  const text = screen.getByLabelText(/Qué sabés del paquete/);
  await userEvent.clear(text);
  await userEvent.type(text, 'cable');
  await userEvent.click(await within(screen.getByRole('dialog')).findByLabelText(/49000000105/));
  await press('Volvió éste');
  expect(sent('/loose/7/assign')).toEqual([{ shipping_id: '49000000105' }]);
});

it('who can only look has nothing to press on the parcels', async () => {
  allowed.mark = false;
  await open();
  expect(screen.queryByLabelText('Etiqueta, serie o EAN')).toBeNull();
  expect(within(screen.getByRole('table')).queryByRole('button')).toBeNull();
});

it('a code read while the last one is being recorded is said, never glued to the next', async () => {
  await open();
  let answer;
  api.post.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
  await scan('49000000102');
  await scan('DEMO-RT-000101');
  expect(await screen.findByText('No se leyó DEMO-RT-000101')).toBeVisible();
  expect(screen.getByLabelText('Etiqueta, serie o EAN')).toHaveValue('');
  answer(await demoApi.post('/scan', { code: '49000000102' }));
  await screen.findByText('Volvió el envío 49000000102');
  expect(screen.getByText('No se leyó DEMO-RT-000101')).toBeVisible();
  await scan('DEMO-RT-000101');
  await waitFor(() => expect(sent('/scan')).toHaveLength(2));
  expect(screen.queryByText('No se leyó DEMO-RT-000101')).toBeNull();
});

it('one parcel is chosen once', async () => {
  await open();
  await scan('7790000000101');
  const choice = await within(screen.getByRole('status')).findByText(/envío 49000000101/);
  api.post.mockImplementationOnce(() => new Promise(() => {}));
  await userEvent.click(choice);
  await userEvent.click(within(screen.getByRole('status')).getByText(/envío 49000000104/));
  expect(sent('/49000000101/return')).toHaveLength(1);
  expect(sent('/49000000104/return')).toEqual([]);
});

it('after each window the next reading goes to the field', async () => {
  await open();
  const field = screen.getByLabelText('Etiqueta, serie o EAN');
  await press('No se lee nada');
  await press('Cancelar');
  expect(field).toHaveFocus();
  await scan('49000000102');
  await userEvent.click(await screen.findByRole('button', { name: 'Vino vacía, rota o incompleta' }));
  await press('Guardar');
  await waitFor(() => expect(field).toHaveFocus());
});

it('looking for another one lets go of the one chosen', async () => {
  await open();
  await press('No se lee nada');
  const text = screen.getByLabelText(/Qué sabés del paquete/);
  await userEvent.type(text, 'auricular');
  await userEvent.click(await within(screen.getByRole('dialog')).findByLabelText(/MAN_DEMO_106/));
  expect(button('Volvió éste')).toBeEnabled();
  await userEvent.clear(text);
  expect(button('Volvió éste')).toBeDisabled();
});

it('an empty list says why', async () => {
  api.get.mockImplementation(async (_url, { params }) => {
    const { data } = await demoApi.get(_url, { params });
    return { data: { ...data, total: 0, parcels: [], loose: [] } };
  });
  render(<CancelledInTransit />);
  expect(await screen.findByText('No hay envíos cancelados por volver.')).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('Salida'), 'Salida: solo sin confirmar');
  expect(await screen.findByText('Ninguno coincide con lo elegido.')).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('Salida'), 'Salida: todas');
  expect(await screen.findByText('No hay envíos cancelados por volver.')).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('Mensajería'), 'Mensajería Sur');
  await press('Sin identificar (1)');
  expect(await screen.findByText('No hay nada sin identificar.')).toBeVisible();
});

it('one already charged that ML delivered stays in sight, and only its mark can be taken off', async () => {
  await open();
  await press('Extraviados (7)');
  const row = (await screen.findByText('49000000087')).closest('tr');
  expect(within(row).getByText(/Mercado Libre dice que se entregó/)).toBeVisible();
  expect(within(row).queryByRole('button', { name: /Volvió|Deshacer/ })).toBeNull();
  await userEvent.click(within(row).getByRole('button', { name: 'Quitar Facturado' }));
  expect(sent('/charge')).toEqual([{ shipping_ids: ['49000000087'], kind: 'invoiced', on: false }]);
});

it('an EAN after a label can be read as another box', async () => {
  await open();
  await scan('49000000102');
  await screen.findByText('Volvió el envío 49000000102');
  const { data } = await demoApi.post('/scan', { code: '49000000102' });
  api.post.mockResolvedValueOnce({ data: { ...data, title: 'Es el producto correcto', maybe_another_box: true, unit_id: 55 } });
  await scan('7790000000101');
  await screen.findByText('Es el producto correcto');
  // If it fails, it can be pressed again: the unit is still on the first box.
  api.post.mockRejectedValueOnce(new Error('Network Error'));
  await press('Es otra caja');
  expect(await screen.findByText('No se anotó')).toBeVisible();
  await press('Es otra caja');
  expect(sent('/scan').slice(1)).toEqual([
    { code: '7790000000101', current: '49000000102' },
    { code: '7790000000101', of_another_box: 55 },
    { code: '7790000000101', of_another_box: 55 },
  ]);
  expect(await screen.findByText(/en 2 envíos cancelados/)).toBeVisible();
});
