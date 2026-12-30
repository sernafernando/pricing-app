/**
 * The customer's history in the chat (owner 03/12): the last 12 months in the panel, everything in "Ver todo". Each
 * source is asked on its own; what is not certain goes apart and one that fails is never shown as empty. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import CustomerHistory from './CustomerHistory';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const NOW = new Date('2026-12-03T15:00:00Z');
const row = (key, day, title, extra) => ({ key, day, title, amount: 100, detail: [], tags: [], doubt: null, void: false, ...extra });
const page = (rows, extra) => ({ rows, count: rows.length, total: 0, purchases: 0, last_purchase: null, doubtful: rows.filter((r) => r.doubt).length, ...extra });
const FUERA = page([row('fuera:1', '2026-11-24', 'Factura A 0004-00018734', { amount: 742180, detail: ['5 productos'] })], {
  total: 742180,
  purchases: 1,
  last_purchase: '2026-11-24',
});
const ML = page(
  [
    row('ml:3', '2026-11-29', 'Teclado', { amount: 61300, detail: ['Venta 3'], tags: [{ text: 'Sin factura vinculada', tone: 'aviso' }] }),
    row('ml:1', '2026-11-14', 'SSD, 2 unidades', { amount: 158900 }),
    row('ml:4', '2026-05-20', 'Auriculares', { doubt: 'el comprador tiene otro documento' }),
  ],
  { total: 158900, purchases: 1, last_purchase: '2026-11-14' },
);

/** `answers`: per source, a page, or a function of the request's params. */
function mount(answers) {
  api.get.mockImplementation((url, { params }) => {
    const answer = answers[url.split('/').at(-1)];
    const data = typeof answer === 'function' ? answer(params) : answer;
    return data ? Promise.resolve({ data }) : Promise.reject(new Error('x'));
  });
  render(<CustomerHistory chatId={1} custId={48213} customer="Demo SRL" sources={Object.keys(answers)} now={NOW} />);
}
const titles = (list) => within(list).getAllByRole('listitem').map((li) => li.textContent);
const figure = (name) => screen.getByText(name).nextSibling;

beforeEach(() => {
  api.get.mockReset();
});

describe('CustomerHistory', () => {
  it('adds the sources and shows the latest operations of all, without the doubtful ones', async () => {
    mount({ fuera: FUERA, ml: ML });
    await waitFor(() => expect(figure('Total con IVA')).toHaveTextContent('$ 901.080'));
    expect(figure('Compras')).toHaveTextContent('2');
    expect(figure('Última compra')).toHaveTextContent('24/11');
    const shown = titles(screen.getByRole('list', { name: 'Últimas operaciones' }));
    expect(shown.map((t) => /Teclado|Factura|SSD/.exec(t)?.[0])).toEqual(['Teclado', 'Factura', 'SSD']);
    expect(shown[0]).toContain('Sin factura vinculada');
    expect(screen.getByText(/Hay operaciones que pueden ser de este cliente/)).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/1/history/ml', { params: { recent: true, limit: 5, offset: 0 } });
  });

  it('shows the invoice, its credit note and the new invoice, and adds them once', async () => {
    mount({
      fuera: page([row('fuera:9', '2026-10-27', 'Factura A 0004-00000009', { amount: 362691 })], { total: 362691, purchases: 1 }),
      ml: page([
        row('nc:8', '2026-10-27', 'Nota de crédito A 0003-00000008', { amount: -362691 }),
        row('fc:7', '2026-10-16', 'Factura A 0003-00000007', { amount: 362691 }),
      ]),
    });
    await waitFor(() => expect(figure('Total con IVA')).toHaveTextContent('$ 362.691'));
    expect(figure('Compras')).toHaveTextContent('1');
    const shown = titles(screen.getByRole('list', { name: 'Últimas operaciones' }));
    expect(shown.map((t) => /(Factura|Nota de crédito) A \S+?\d{8}/.exec(t)?.[0])).toEqual([
      'Factura A 0004-00000009',
      'Nota de crédito A 0003-00000008',
      'Factura A 0003-00000007',
    ]);
    expect(shown[1]).toMatch(/-\s?\$\s?362\.691/);
  });

  it('says which source failed, gives no incomplete total and asks only that one again', async () => {
    let ok = false;
    mount({ fuera: FUERA, tn: () => (ok ? page([], { total: 1000, purchases: 1 }) : null) });
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar Tienda Nube. Lo demás está completo.');
    expect(screen.getByText('Factura A 0004-00018734')).toBeInTheDocument();
    expect(screen.queryByText('Total con IVA')).not.toBeInTheDocument();
    ok = true;
    api.get.mockClear();
    await userEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(figure('Total con IVA')).toHaveTextContent('$ 743.180'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('a page that ends in doubtful ones hides no older operation of another source', async () => {
    mount({
      fuera: page([row('fuera:1', '2026-02-01', 'Factura vieja')]),
      ml: { ...page([row('ml:1', '2026-11-20', 'Dudosa', { doubt: 'falta el documento' })]), count: 9, doubtful: 9 },
    });
    expect(await screen.findByText('Factura vieja')).toBeInTheDocument();
    expect(screen.queryByText('Dudosa')).not.toBeInTheDocument();
    expect(await screen.findByText(/Hay operaciones que pueden ser de este cliente/)).toBeInTheDocument();
    expect(screen.queryByText(/Sin operaciones/)).not.toBeInTheDocument();
  });

  it('shows no figures of sources that sell nothing', async () => {
    mount({ guarantees: page([row('case:1', '2026-11-10', 'RMA-2026-0312', { amount: null })]) });
    expect(await screen.findByText('RMA-2026-0312')).toBeInTheDocument();
    expect(screen.queryByText('Total con IVA')).not.toBeInTheDocument();
    expect(screen.queryByText(/El total no suma/)).not.toBeInTheDocument();
  });

  it('opens everything, filters by source and keeps the doubtful apart with the reason', async () => {
    const user = userEvent.setup();
    mount({ fuera: FUERA, ml: ML });
    await user.click(screen.getByRole('button', { name: 'Ver todo' }));
    expect(screen.getByRole('heading', { name: 'Historial de Demo SRL' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/1/history/fuera', { params: { recent: false, limit: 50, offset: 0 } });
    const all = await screen.findByRole('list', { name: 'Operaciones' });
    await waitFor(() => expect(titles(all)).toHaveLength(3));
    expect(within(all).getByText(/24\/11\/2026 · 5 productos/)).toBeInTheDocument();
    const doubtful = screen.getByRole('list', { name: 'Pueden ser de este cliente' });
    expect(titles(doubtful)).toEqual([expect.stringContaining('el comprador tiene otro documento')]);
    await user.click(screen.getByRole('button', { name: 'Por fuera', pressed: false }));
    expect(titles(screen.getByRole('list', { name: 'Operaciones' }))).toHaveLength(1);
    expect(screen.queryByRole('list', { name: 'Pueden ser de este cliente' })).not.toBeInTheDocument();
    expect(screen.queryByText(/Puede faltar alguna venta/, { selector: '.modal-tesla *' })).not.toBeInTheDocument();
  });

  it('"Ver más" never leaves a gap: older rows of a finished source wait for the ones in between', async () => {
    const user = userEvent.setup();
    const ml = [row('ml:9', '2026-11-20', 'ML nueva'), row('ml:8', '2026-10-01', 'ML media'), row('ml:7', '2026-01-05', 'ML vieja')];
    mount({
      fuera: page([row('fuera:1', '2026-02-01', 'Factura vieja')]),
      ml: ({ offset, recent }) => (recent ? page([]) : { ...page(ml.slice(offset, offset + 2)), count: 3 }),
    });
    await user.click(screen.getByRole('button', { name: 'Ver todo' }));
    expect(await screen.findByText('Se ven 2. Hay más.')).toBeInTheDocument();
    expect(titles(screen.getByRole('list', { name: 'Operaciones' })).join()).not.toContain('Factura vieja');
    await user.click(screen.getByRole('button', { name: 'Ver más' }));
    expect(api.get).toHaveBeenLastCalledWith('/whatsapp/chats/1/history/ml', { params: { recent: false, limit: 50, offset: 2 } });
    await waitFor(() => expect(titles(screen.getByRole('list', { name: 'Operaciones' }))).toHaveLength(4));
    expect(titles(screen.getByRole('list', { name: 'Operaciones' }))[2]).toContain('Factura vieja');
    expect(screen.queryByRole('button', { name: 'Ver más' })).not.toBeInTheDocument();
  });
});
