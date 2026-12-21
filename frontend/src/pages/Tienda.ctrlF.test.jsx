/**
 * buscar-en-tabla in Tienda: Ctrl+F (Cmd+F) opens the table find focused, from anywhere on the page (the table, a
 * field), in the old view and the new one; Esc closes it. Where the find is not shown (Notebooks / PCs) Ctrl+F goes to
 * the page's search box, as before -- never swallowed.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const producto = { item_id: 1, codigo: 'C1', descripcion: 'CAMARA TAPO', marca: 'TP-LINK', stock: 1, moneda_costo: 'USD', costo: 10 };
const CATALOGO = { total: 0, page: 1, page_size: 20, columnas: [], grupos: [], facetas: [] };

beforeEach(() => {
  localStorage.removeItem('tienda.vistaEquipos');
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos: [producto], total: 1 } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  api.get.mockImplementation((url) => {
    if (url === '/catalogo-equipos') return Promise.resolve({ data: CATALOGO });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
});

async function abrirTienda({ vistaNueva }) {
  if (vistaNueva) localStorage.setItem('tienda.vistaNueva', '1');
  else localStorage.removeItem('tienda.vistaNueva');
  await act(async () => {
    renderWithRouter(<Tienda />, { initialEntries: ['/tienda'] });
  });
  await waitFor(() => expect(screen.getAllByText('CAMARA TAPO').length).toBeGreaterThan(0));
}

// Returns whether the page let the browser have the key (false: it took it).
const ctrlF = (target, extra = {}) => {
  let notCancelled;
  act(() => {
    notCancelled = fireEvent.keyDown(target, { key: 'f', code: 'KeyF', ctrlKey: true, ...extra });
  });
  return notCancelled;
};
const findBox = () => screen.queryByRole('searchbox', { name: 'Buscar en toda la tabla' });
const buscador = () => screen.getByPlaceholderText('Buscar productos...');

describe.each([
  ['the new view', true],
  ['the old view', false],
])('Tienda, %s: Ctrl+F opens "Buscar en la tabla"', (_, vistaNueva) => {
  it('from the page: opens it focused, takes the key from the browser, and Esc closes it', async () => {
    await abrirTienda({ vistaNueva });

    expect(ctrlF(document.body)).toBe(false);

    expect(findBox()).toHaveFocus();
    await userEvent.keyboard('{Escape}');
    expect(findBox()).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /buscar en la tabla/i })).toBeInTheDocument();
  });

  it('with the focus inside the table or in the search box, and Cmd+F too', async () => {
    await abrirTienda({ vistaNueva });

    ctrlF(screen.getAllByText('CAMARA TAPO')[0]);
    expect(findBox()).toHaveFocus();
    await userEvent.keyboard('{Escape}');

    buscador().focus();
    ctrlF(buscador());
    expect(findBox()).toHaveFocus();
    await userEvent.keyboard('{Escape}');

    ctrlF(document.body, { ctrlKey: false, metaKey: true });
    expect(findBox()).toHaveFocus();
  });

  it('a second Ctrl+F inside the open find is the browser\'s', async () => {
    await abrirTienda({ vistaNueva });
    ctrlF(document.body);

    expect(ctrlF(findBox())).toBe(true);
    expect(findBox()).toHaveFocus();
  });
});

describe('Tienda without the find (Notebooks / PCs)', () => {
  it('Ctrl+F goes to the page\'s search box', async () => {
    await abrirTienda({ vistaNueva: true });
    await userEvent.click(within(screen.getByRole('group', { name: 'Catálogo' })).getByRole('button', { name: 'Notebooks' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: /buscar en la tabla/i })).not.toBeInTheDocument());

    expect(ctrlF(document.body)).toBe(false);

    expect(buscador()).toHaveFocus();
    expect(findBox()).not.toBeInTheDocument();
  });
});
