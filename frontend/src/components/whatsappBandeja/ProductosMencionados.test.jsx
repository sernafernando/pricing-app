/**
 * The products a chat mentions (WhatsApp <-> producto, W2): a card per product with its ML list price and stock, the
 * listings named and the last mention, linking to the product in Tienda (sellers work there, never Publicaciones ML).
 * Names and numbers are made up.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ProductosMencionados from './ProductosMencionados';
import api from '../../services/api';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));
const permisos = { lista: ['productos.ver_tienda'] };
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => permisos.lista.includes(codigo) }),
}));

const enRouter = (ui) => <MemoryRouter>{ui}</MemoryRouter>;
const montar = (props) => render(enRouter(<ProductosMencionados chatId={7} ahora={AHORA} {...props} />));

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

beforeEach(() => {
  vi.clearAllMocks();
  permisos.lista = ['productos.ver_tienda'];
});

describe('ProductosMencionados', () => {
  it("shows each mentioned product with its price, stock and listings, linking to it in Tienda", async () => {
    api.get.mockResolvedValue({ data: { items: [ARCHER, TINTA] } });
    montar();

    const seccion = await screen.findByRole('region', { name: 'Productos mencionados' });
    expect(api.get).toHaveBeenCalledWith('/whatsapp/chats/7/productos');
    const [archer, tinta] = within(seccion).getAllByRole('listitem');
    const link = within(archer).getByRole('link', { name: 'ROUTER ARCHER AX55' });
    expect(link).toHaveAttribute('href', '/tienda?search=ARCHER-AX55');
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

  it('shows the product without a link when the user cannot open Tienda, never Publicaciones ML', async () => {
    permisos.lista = [];
    api.get.mockResolvedValue({ data: { items: [ARCHER] } });
    montar();

    const seccion = await screen.findByRole('region', { name: 'Productos mencionados' });
    expect(within(seccion).getByText('ROUTER ARCHER AX55')).toBeInTheDocument();
    expect(within(seccion).queryByRole('link')).not.toBeInTheDocument();
  });

  it('shows nothing when the chat names no product', async () => {
    api.get.mockResolvedValue({ data: { items: [] } });
    const { container } = montar();
    await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
    await Promise.resolve();
    expect(container).toBeEmptyDOMElement();
  });

  it('says so when they cannot be read, without breaking the panel', async () => {
    api.get.mockRejectedValue({ response: { status: 500 } });
    montar();
    const seccion = await screen.findByRole('region', { name: 'Productos mencionados' });
    expect(within(seccion).getByText('No se pudieron leer los productos mencionados.')).toBeInTheDocument();
  });

  it("never shows the previous chat's products while the next one loads", async () => {
    api.get.mockResolvedValueOnce({ data: { items: [ARCHER] } }).mockReturnValueOnce(new Promise(() => {}));
    const { rerender } = montar();
    await screen.findByRole('link', { name: 'ROUTER ARCHER AX55' });
    rerender(enRouter(<ProductosMencionados chatId={8} ahora={AHORA} />));
    expect(screen.queryByRole('link', { name: 'ROUTER ARCHER AX55' })).not.toBeInTheDocument();
    expect(api.get).toHaveBeenLastCalledWith('/whatsapp/chats/8/productos');
  });

  it('reads them again when a new message arrives', async () => {
    api.get.mockResolvedValueOnce({ data: { items: [] } }).mockResolvedValueOnce({ data: { items: [ARCHER] } });
    const { rerender } = montar({ version: '2026-12-09T11:00:00-03:00' });
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledTimes(1));
    rerender(enRouter(<ProductosMencionados chatId={7} ahora={AHORA} version="2026-12-09T11:05:00-03:00" />));
    expect(await screen.findByRole('link', { name: 'ROUTER ARCHER AX55' })).toBeInTheDocument();
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it.each([403, 404])('shows nothing when the answer is %i (no permission, or the chat is no longer readable)', async (status) => {
    api.get.mockRejectedValue({ response: { status } });
    const { container } = montar();
    await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(container).toBeEmptyDOMElement();
  });
});
