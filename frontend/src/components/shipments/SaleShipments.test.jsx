/** The Envío box of a sale: what it has, what may be done with it, and that nothing is loaded twice by accident. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import SaleShipments from './SaleShipments';
import api from '../../services/api';
import { printZpl } from '../../services/zebraPrint';
import { SHIPMENT, SHIPMENTS } from '../../test/saleShipmentsFixtures';

let permissions;
let live;
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => permissions.includes(code) }),
}));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../../services/zebraPrint', () => ({ printZpl: vi.fn() }));
vi.mock('../../hooks/useSSEChannel', () => ({
  useSSEChannel: (channel, callback) => {
    live = { channel, callback };
  },
}));

const URL = '/ventas-fuera-pedidos/41/envios';
const ONE = `${URL}/${SHIPMENT.shipping_id}`;
const box = () => screen.queryByRole('region', { name: 'Envío' });
const button = (name) => screen.queryByRole('button', { name });
const dialog = () => within(screen.getByRole('dialog', { name: /Venta N° 41/ }));
const reads = () => api.get.mock.calls.filter(([url]) => url === URL).length;
const failure = (status, message) => Object.assign(new Error(message), { response: { status, data: { error: { message } } } });

function answers(data) {
  api.get.mockImplementation((url) =>
    Promise.resolve({ data: url === URL ? data : url.endsWith('/cordon') ? { cordon: 'Cordón 1' } : '^XA^XZ' }),
  );
}
async function show(data, props = {}) {
  answers(data);
  const ui = (more) => (
    <MemoryRouter>
      <SaleShipments saleId={41} version="v1" cancelled={false} unsaved={false} {...props} {...more} />
    </MemoryRouter>
  );
  const { rerender } = render(ui());
  await waitFor(() => expect(reads()).toBe(1));
  await act(async () => {});
  return { change: (more) => rerender(ui(more)) };
}

beforeEach(() => {
  vi.clearAllMocks();
  permissions = ['ventas_fuera.enter_orders', 'pedidos.crear_envio_flex', 'envios_flex.ver', 'documentos.imprimir'];
});

describe('loading it', () => {
  it('asks before giving it to a logistics that does not do that zone', async () => {
    const user = userEvent.setup();
    const ask = { code: 'FUERA_DE_ZONA', message: 'Elite Demo no hace Cañuelas (CP 1814).', logistica: 'Elite Demo', zona: 'Cañuelas (CP 1814)' };
    await show(SHIPMENTS.none);
    await user.click(button('Cargar envío'));
    await user.selectOptions(dialog().getByLabelText('Logística'), 'Logística Demo Sur');
    api.post.mockRejectedValueOnce({ response: { status: 409, data: { error: ask } } });
    await user.click(dialog().getByRole('button', { name: 'Crear envío' }));
    await user.click(await screen.findByRole('button', { name: 'Elegir otra' }));
    expect(dialog().getByLabelText('Destinatario *')).toHaveValue('Comercio Demo SA');

    api.post.mockRejectedValueOnce({ response: { status: 409, data: { error: ask } } });
    api.post.mockResolvedValueOnce({ data: SHIPMENTS.loaded });
    await user.click(dialog().getByRole('button', { name: 'Crear envío' }));
    await user.click(await screen.findByRole('button', { name: 'Asignar igual' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Se cargó el envío.');
    expect(api.post.mock.calls.map(([, body]) => body.asignar_igual)).toEqual([undefined, undefined, true]);
  });

  it('starts with the data of the customer and sends what is in the window', async () => {
    const user = userEvent.setup();
    await show(SHIPMENTS.none);
    expect(screen.getByText('Esta venta todavía no tiene un envío cargado.')).toBeVisible();
    await user.click(button('Cargar envío'));
    expect(dialog().getByLabelText('Destinatario *')).toHaveValue('Comercio Demo SA');
    expect(dialog().getByLabelText('Calle')).toHaveValue('Calle Inventada');
    expect(await dialog().findByText('Cordón 1')).toBeVisible();
    // The fields of GBP are only of Preparación.
    expect(dialog().queryByLabelText(/ERP/)).toBeNull();
    await user.selectOptions(dialog().getByLabelText('Logística'), 'Logística Demo Sur');
    await user.type(dialog().getByLabelText('Mensaje para depósito'), 'Frágil');
    api.post.mockResolvedValue({ data: SHIPMENTS.loaded });
    await user.click(dialog().getByRole('button', { name: 'Crear envío' }));

    expect(await screen.findByRole('status')).toHaveTextContent('Se cargó el envío.');
    const [[url, { fecha_envio: date, ...body }]] = api.post.mock.calls;
    expect(url).toBe(URL);
    expect(date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(body).toEqual({
      receiver_name: 'Comercio Demo SA',
      phone: '11 5555-0100',
      street_name: 'Calle Inventada',
      street_number: '742',
      zip_code: '1000',
      city_name: 'Ciudad Demo',
      comment: null,
      deposito_mensaje: 'Frágil',
      logistica_id: 2,
      transporte_id: null,
      seen: 0,
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByText('Pendiente')).toBeVisible();
  });

  it('a refusal stays in the window with what was written, and pressing again does not ask for a second one', async () => {
    const user = userEvent.setup();
    await show(SHIPMENTS.none);
    await user.click(button('Cargar envío'));
    await user.type(dialog().getByLabelText('Observaciones'), 'Timbre 2');
    api.post.mockRejectedValue(failure(409, 'Esta venta ya tiene un envío cargado.'));
    answers(SHIPMENTS.loaded); // somebody else did it
    await user.click(dialog().getByRole('button', { name: 'Crear envío' }));
    expect(await dialog().findByRole('alert')).toHaveTextContent('Esta venta ya tiene un envío cargado.');
    expect(dialog().getByLabelText('Observaciones')).toHaveValue('Timbre 2');
    await waitFor(() => expect(button('Cargar otro envío')).not.toBeNull());
    await user.click(dialog().getByRole('button', { name: 'Crear envío' }));
    expect(api.post.mock.calls.map(([, { seen }]) => seen)).toEqual([0, 0]);
  });

  it('another one is asked for on purpose', async () => {
    const user = userEvent.setup();
    await show(SHIPMENTS.loaded);
    await user.click(button('Cargar otro envío'));
    api.post.mockResolvedValue({ data: SHIPMENTS.loaded });
    await user.click(dialog().getByRole('button', { name: 'Crear envío' }));
    expect(api.post.mock.calls[0][1].seen).toBe(1);
  });

  it('not with changes that are not saved', async () => {
    await show(SHIPMENTS.none, { unsaved: true });
    expect(screen.getByText('Guardá los cambios antes de cargar el envío.')).toBeVisible();
    expect(button('Cargar envío')).toBeDisabled();
  });

  it('switched off there is no box, and who may not load it is told', async () => {
    await show(SHIPMENTS.off);
    expect(box()).toBeNull();
    answers(SHIPMENTS.noPermission);
    await act(async () => live.callback());
    expect(await screen.findByText('Para cargar el envío, pedile permiso a un administrador.')).toBeVisible();
    expect(screen.queryAllByRole('button')).toHaveLength(0);
  });
});

describe('one that is there', () => {
  it('says how it goes, its cost, the markup of the sale with it and where it is in Envíos', async () => {
    await show(SHIPMENTS.loaded);
    expect(screen.getByText('Calle Inventada 742, Ciudad Demo (1000)')).toBeVisible();
    expect(screen.getByText('Todavía no')).toBeVisible();
    expect(screen.getByText('$ 3.500,00')).toBeVisible();
    expect(screen.getByText('Envío real')).toBeVisible();
    expect(screen.getByText('Markup con el envío').nextSibling).toHaveTextContent('10,89 %');
    expect(screen.getByRole('link', { name: SHIPMENT.shipping_id })).toHaveAttribute(
      'href',
      `/pedidos-preparacion?tab=envios-flex&fecha=2026-12-29&envio=${SHIPMENT.shipping_id}`,
    );
  });

  it('without the permissions there is no cost, no markup, no link and no label', async () => {
    permissions = ['ventas_fuera.enter_orders'];
    await show({ ...SHIPMENTS.loaded, markup: null, shipments: [{ ...SHIPMENT, cost: null, cost_source: null }] });
    expect(screen.getByText(SHIPMENT.shipping_id)).toBeVisible();
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByText(/Costo|Markup/)).toBeNull();
    expect(button('Imprimir etiqueta')).toBeNull();
  });

  it('a cost that nobody knows says so', async () => {
    await show({ ...SHIPMENTS.loaded, markup: null, shipments: [{ ...SHIPMENT, cost: null, cost_source: 'desconocido' }] });
    expect(screen.getByText('Envío sin costo')).toBeVisible();
    expect(screen.queryByText('Markup con el envío')).toBeNull();
  });

  it('is corrected with what it had, also a carrier that is not used any more', async () => {
    const user = userEvent.setup();
    const old = { ...SHIPMENT, logistica_id: 9, logistica: 'Logística Vieja' };
    await show({ ...SHIPMENTS.loaded, shipments: [old] });
    await user.click(button('Corregir'));
    expect(dialog().getByLabelText('Fecha de envío')).toHaveValue('2026-12-29');
    expect(dialog().getByLabelText('Logística')).toHaveDisplayValue('Logística Vieja');
    await user.clear(dialog().getByLabelText('Número'));
    await user.type(dialog().getByLabelText('Número'), '900');
    api.put.mockResolvedValue({ data: SHIPMENTS.loaded });
    await user.click(dialog().getByRole('button', { name: 'Guardar' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Se corrigió el envío.');
    const [[url, body]] = api.put.mock.calls;
    expect(url).toBe(ONE);
    expect(body).toMatchObject({ street_number: '900', logistica_id: 9, fecha_envio: '2026-12-29' });
    expect(body).not.toHaveProperty('seen');
  });

  it('says why a label is not printed', async () => {
    const user = userEvent.setup();
    await show(SHIPMENTS.loaded);
    await user.click(button('Imprimir etiqueta'));
    api.get.mockRejectedValueOnce(failure(404, 'Ese envío no está.'));
    await user.click(button('Imprimir'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Ese envío no está.');
    expect(printZpl).not.toHaveBeenCalled();
  });

  it('prints a label for each package', async () => {
    const user = userEvent.setup();
    printZpl.mockResolvedValue({ method: 'zebra' });
    await show(SHIPMENTS.loaded);
    await user.click(button('Imprimir etiqueta'));
    const packages = screen.getByLabelText(/Bultos/);
    await user.clear(packages);
    expect(button('Imprimir')).toBeDisabled();
    await user.type(packages, '3');
    await user.selectOptions(screen.getByLabelText('Tipo de domicilio'), 'Comercial');
    await user.click(button('Imprimir'));
    expect(await screen.findByRole('status')).toHaveTextContent('La etiqueta se mandó a la impresora.');
    expect(api.get).toHaveBeenCalledWith(`/etiquetas-envio/${SHIPMENT.shipping_id}/etiqueta-manual`, {
      params: { num_bultos: 3, tipo_domicilio_manual: 'Comercial' },
    });
    expect(printZpl).toHaveBeenCalledWith('^XA^XZ', SHIPMENT.shipping_id);
  });

  it('is read again when the sale is saved and when something changes in Envíos', async () => {
    const { change } = await show(SHIPMENTS.loaded);
    change({ version: 'v2' });
    await waitFor(() => expect(reads()).toBe(2));
    expect(live.channel).toBe('etiquetas:changed');
    // A burst is one reading.
    await act(async () => [1, 2, 3].forEach(() => live.callback()));
    await waitFor(() => expect(reads()).toBe(3));
    await act(async () => live.callback());
    expect(reads()).toBe(3);
  });
});

describe('the sale moves', () => {
  it('another customer: it warns, and offers to correct it only while it may', async () => {
    await show(SHIPMENTS.otherCustomer);
    expect(screen.getByText(/Cambió el cliente de la venta/)).toHaveTextContent('Comercio Demo SA');
    expect(screen.getByText(/corregilo/)).toBeVisible();
    const [shipment] = SHIPMENTS.otherCustomer.shipments;
    answers({ ...SHIPMENTS.otherCustomer, shipments: [{ ...shipment, can_correct: false }] });
    await act(async () => live.callback());
    expect(await screen.findByText(/avisale a Preparación/)).toBeVisible();
    expect(button('Corregir')).toBeNull();
  });

  it('annulled: the shipment says why, and one on its way asks to tell Preparación', async () => {
    await show(SHIPMENTS.cancelled, { cancelled: true });
    expect(screen.getByText('Cancelado')).toBeVisible();
    expect(screen.getByText('Se anuló la venta N° 41: Se arrepintió')).toBeVisible();
    expect(screen.queryAllByRole('button')).toHaveLength(0);
    answers(SHIPMENTS.onItsWay);
    await act(async () => live.callback());
    expect(await screen.findByText(/No se canceló solo: avisale a Preparación/)).toBeVisible();
    expect(screen.getByText('En tránsito')).toBeVisible();
  });

  it('annulled without a shipment there is no box', async () => {
    await show(SHIPMENTS.noPermission, { cancelled: true });
    expect(box()).toBeNull();
  });
});
