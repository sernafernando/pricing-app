/** The list of the sales loaded in Pricing (odoo-roadmap G), in its page: what it asks, what it shows, and that going
 * back finds it as it was. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import userEvent from '@testing-library/user-event';
import VentaFueraPedidos from '../../pages/VentaFueraPedidos';
import api from '../../services/api';
import { LIST_INVOICE } from '../../test/saleInvoicesFixtures';
import { LISTA, PEDIDO, PEDIDO_CONFIRMADO, responder, responderPost, row, salesPage } from '../../test/ventaFueraPedidosFixtures';
import { SALE_STATES } from './saleState';

let phone = false;
vi.mock('../../hooks/useIsPhone', () => ({ default: () => phone }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

const URL = '/ventas-fuera-pedidos';
const asked = () => api.get.mock.calls.filter(([url]) => url === URL).map(([, { params }]) => params);
const chips = () => within(screen.getByRole('group', { name: 'Estado' }));
const open = (id) => screen.findByRole('button', { name: new RegExp(`Abrir la venta ${id} `) });
const show = () =>
  render(
    <MemoryRouter>
      <VentaFueraPedidos />
    </MemoryRouter>,
  );

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  phone = false;
  api.get.mockImplementation(responder());
  api.post.mockImplementation(responderPost());
});

describe('The list of sales', () => {
  it('has one filter for each state, with its count, and says the state of each sale', async () => {
    const states = Object.keys(SALE_STATES);
    const rows = states.map((state, i) =>
      row({ ...PEDIDO_CONFIRMADO, id: 60 + i, factura: state === 'invoiced' ? LIST_INVOICE : null }, state),
    );
    api.get.mockImplementation(responder({ '': salesPage(rows, { counts: { draft: 7, invoiced: 1200 }, total: 1207 }) }));
    show();
    await open(60);
    expect(chips().getAllByRole('button').map((chip) => chip.textContent.replace(/\s+/g, ' '))).toEqual([
      'Todas · 1.207',
      'Borradores · 7',
      'Enviando · 0',
      'Sin respuesta · 0',
      'En revisión · 0',
      'Rechazadas · 0',
      'Cerradas sin emitir · 0',
      'Facturadas · 1.200',
      'Con nota de crédito · 0',
      'Anuladas · 0',
    ]);
    const table = within(screen.getByRole('table', { name: 'Ventas' }));
    for (const state of states.filter((s) => s !== 'invoiced')) {
      expect(table.getByText(SALE_STATES[state].text)).toBeVisible();
    }
    expect(table.getByText('Factura A 00001-00000007')).toBeVisible();
    expect(table.getByText('PRUEBA · ARCA homologación')).toBeVisible();
  });

  it('asks the server for each filter, always from the first page', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '': { ...LISTA, total: 120 } }));
    show();
    await open(41);
    expect(asked()).toEqual([{ limit: 50, offset: 0 }]);
    await user.click(screen.getByRole('button', { name: 'Página 2' }));
    await waitFor(() => expect(asked().at(-1)).toEqual({ limit: 50, offset: 50 }));
    await user.click(chips().getByRole('button', { name: /^Borradores/ }));
    await waitFor(() => expect(asked().at(-1)).toEqual({ state: 'draft', limit: 50, offset: 0 }));
    await user.click(screen.getByRole('switch', { name: 'Sin envío' }));
    await user.selectOptions(screen.getByRole('combobox', { name: 'Vendedor' }), 'Beto Demo');
    await user.type(screen.getByRole('searchbox', { name: 'Buscar' }), ' demo ');
    await waitFor(() =>
      expect(asked().at(-1)).toEqual({
        q: 'demo',
        state: 'draft',
        no_shipment: true,
        seller_id: '12',
        limit: 50,
        offset: 0,
      }),
    );
    // Typing asks when it rests, not at each key.
    expect(asked().filter(({ q }) => q)).toHaveLength(1);
  });

  it('going back finds the filters as they were and reads the list again', async () => {
    const user = userEvent.setup();
    show();
    await user.click(await screen.findByRole('switch', { name: 'Sin envío' }));
    await user.click(await open(41));
    expect(await screen.findByRole('heading', { name: 'Borrador N° 41' })).toBeVisible();
    expect(screen.queryByRole('group', { name: 'Estado' })).toBeNull();
    const before = asked().length;
    await user.click(screen.getByRole('button', { name: 'Volver a la lista' }));
    expect(await screen.findByRole('switch', { name: 'Sin envío' })).toBeChecked();
    await waitFor(() => expect(asked()).toHaveLength(before + 1));
    expect(asked().at(-1)).toEqual({ no_shipment: true, limit: 50, offset: 0 });
  });

  it('a row says where its shipment is, and how many there are', async () => {
    api.get.mockImplementation(
      responder({
        '': salesPage([
          row(PEDIDO, 'draft', { status: 'ready_to_ship', flag: null, count: 2 }),
          row({ ...PEDIDO, id: 39 }, 'cancelled', { status: 'ready_to_ship', flag: 'envio_cancelado', count: 1 }),
          row({ ...PEDIDO, id: 38 }, 'draft'),
        ]),
      }),
    );
    show();
    const line = async (id) => within((await open(id)).closest('tr'));
    expect((await line(41)).getByText('Pendiente')).toBeVisible();
    expect((await line(41)).getByText('2 envíos')).toBeVisible();
    expect((await line(39)).getByText('Cancelado')).toBeVisible();
    expect((await line(38)).getByText('Sin envío')).toBeVisible();
  });

  it('without shipments nor other sellers, it does not speak of them', async () => {
    api.get.mockImplementation(responder({ '': { ...LISTA, sellers: [], with_shipments: false } }));
    show();
    await open(41);
    expect(screen.queryByText('Sin envío')).toBeNull();
    expect(screen.queryByRole('columnheader', { name: 'Envío' })).toBeNull();
    expect(screen.queryByRole('combobox', { name: 'Vendedor' })).toBeNull();
  });

  it('tells no sales at all from none with these filters', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '': salesPage([]) }));
    show();
    expect(await screen.findByText(/Todavía no hay ventas cargadas/)).toBeVisible();
    await user.click(chips().getByRole('button', { name: /^Anuladas/ }));
    await user.click(await screen.findByRole('button', { name: 'Quitar los filtros' }));
    expect(await screen.findByText(/Todavía no hay ventas cargadas/)).toBeVisible();
    await waitFor(() => expect(asked().at(-1)).toEqual({ limit: 50, offset: 0 }));
  });

  it('a page that emptied goes to the last one there is', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(responder({ '': { ...LISTA, total: 120 } }));
    show();
    await open(41);
    api.get.mockImplementation((url, options) =>
      responder({ '': options?.params?.offset === 50 ? { ...LISTA, total: 30, pedidos: [] } : { ...LISTA, total: 30 } })(url),
    );
    await user.click(screen.getByRole('button', { name: 'Página 2' }));
    await waitFor(() => expect(asked().at(-1)).toEqual({ limit: 50, offset: 0 }));
    expect(await open(41)).toBeVisible();
  });

  it('an answer that comes late does not replace a newer one', async () => {
    const user = userEvent.setup();
    show();
    await open(41);
    let late;
    const answer = responder({ '': salesPage([row({ ...PEDIDO, id: 77 }, 'draft')]) });
    api.get.mockImplementation((url, options) =>
      options?.params?.state === 'draft' ? new Promise((resolve) => (late = resolve)) : answer(url),
    );
    await user.click(chips().getByRole('button', { name: /^Borradores/ }));
    await waitFor(() => expect(late).toBeDefined());
    await user.click(chips().getByRole('button', { name: /^Facturadas/ }));
    expect(await open(77)).toBeVisible();
    late({ data: LISTA });
    await waitFor(() => expect(screen.getByRole('region', { name: 'Ventas' })).toHaveAttribute('aria-busy', 'false'));
    expect(screen.queryByRole('button', { name: /Abrir la venta 41 / })).toBeNull();
  });

  it('a list that could not be read can be asked again', async () => {
    const user = userEvent.setup();
    api.get.mockImplementation(
      responder({ '': Object.assign(new Error(), { response: { status: 500, data: { error: { message: 'No anduvo' } } } }) }),
    );
    show();
    expect(await screen.findByRole('alert')).toHaveTextContent('No anduvo');
    api.get.mockImplementation(responder());
    await user.click(screen.getByRole('button', { name: 'Reintentar' }));
    expect(await open(41)).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('on a phone each sale is a card that opens it', async () => {
    const user = userEvent.setup();
    phone = true;
    show();
    const card = await open(40);
    expect(card).toHaveTextContent('N° 40 · 23/12/2026 · Ana Demo');
    expect(card).toHaveTextContent('Factura A 00001-00000007');
    expect(card).toHaveTextContent('$ 1.469,82');
    await user.click(card);
    expect(await screen.findByRole('heading', { name: 'Venta N° 40' })).toBeVisible();
  });
});
