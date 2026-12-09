/**
 * The products a chat mentions (WhatsApp <-> producto, W2): a card per product with its ML list price and stock, the
 * listings named and the last mention, linking to the product in Publicaciones ML (its ficha). Names and numbers are
 * made up.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import ProductosMencionados from './ProductosMencionados';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const AHORA = new Date('2026-12-09T15:00:00-03:00');
const ARCHER = {
  item_id: 456,
  codigo: 'ARCHER-AX55',
  descripcion: 'ROUTER ARCHER AX55',
  precio_lista_ml: 129900,
  stock: 3,
  mlas: ['MLA1100000001'],
  menciones: 2,
  ultima_mencion: '2026-12-09T11:00:00-03:00',
};
const TINTA = { ...ARCHER, item_id: 457, codigo: 'TINTA-544', descripcion: 'TINTA EPSON 544', precio_lista_ml: null, stock: 0, mlas: [], menciones: 1 };

beforeEach(() => vi.clearAllMocks());

describe('ProductosMencionados', () => {
  it("shows each mentioned product with its price, stock and listings, linking to its ficha", async () => {
    api.get.mockResolvedValue({ data: { items: [ARCHER, TINTA] } });
    render(<ProductosMencionados chatId={7} ahora={AHORA} />);

    const seccion = await screen.findByRole('region', { name: 'Productos mencionados' });
    expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/7/productos');
    const [archer, tinta] = within(seccion).getAllByRole('listitem');
    const link = within(archer).getByRole('link', { name: 'ROUTER ARCHER AX55' });
    expect(link).toHaveAttribute('href', '/ml-publicaciones?vista=producto&prod=456');
    expect(archer).toHaveTextContent('ARCHER-AX55');
    expect(archer).toHaveTextContent('$ 129.900');
    expect(archer).toHaveTextContent('Stock 3');
    expect(archer).toHaveTextContent('MLA1100000001');
    expect(archer).toHaveTextContent('2 mensajes · 11:00');
    // No price is "Sin precio", never $ 0; no stock reads as 0.
    expect(tinta).toHaveTextContent('Sin precio');
    expect(tinta).toHaveTextContent('Stock 0');
    expect(tinta).toHaveTextContent('1 mensaje ·');
  });

  it('shows nothing when the chat names no product', async () => {
    api.get.mockResolvedValue({ data: { items: [] } });
    const { container } = render(<ProductosMencionados chatId={7} ahora={AHORA} />);
    await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
    await Promise.resolve();
    expect(container).toBeEmptyDOMElement();
  });

  it('says so when they cannot be read, without breaking the panel', async () => {
    api.get.mockRejectedValue({ response: { status: 500 } });
    render(<ProductosMencionados chatId={7} ahora={AHORA} />);
    const seccion = await screen.findByRole('region', { name: 'Productos mencionados' });
    expect(within(seccion).getByText('No se pudieron leer los productos mencionados.')).toBeInTheDocument();
  });
});
