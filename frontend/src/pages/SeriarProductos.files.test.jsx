import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import { fileColumn, products, severalProducts } from '../test/serialsFixtures';
import { openBlob } from '../utils/openBlob';
import SeriarProductos from './SeriarProductos';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../utils/openBlob', () => ({ openBlob: vi.fn() }));

const answer = (columns, saved = false) => ({ data: { saved, columns } });
const TXT = new File(['SN-1\nSN-2'], 'series-monitor.txt', { type: 'text/plain' });
const EXCEL = new File(['x'], 'series.xlsx');

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url) => {
    if (url === '/config-operaciones/tabs') return { data: [] };
    if (url === '/serial-units/products') return { data: products };
    if (url === '/serial-units/file-example') return { data: 'the example' };
    return { data: { enabled: true, purchases: [] } };
  });
});

const open = (path) => render(<MemoryRouter initialEntries={[`/seriar-productos?${path}`]}><SeriarProductos /></MemoryRouter>);
const choose = async (file) => userEvent.upload(await screen.findByLabelText('Archivo con las series'), file);
const sent = (call = -1) => Object.fromEntries(api.post.mock.calls.at(call)[1]);
const row = (name) => screen.getByText(name).closest('li');

describe('Seriar productos, from a file', () => {
  it('a TXT of one product: how it would be, and then loading it', async () => {
    open('');
    await userEvent.click(await screen.findByRole('button', { name: 'Subir un TXT' }));
    expect(screen.queryByLabelText('Archivo con las series')).toBeNull();
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir Monitor demo 24" IPS' }));
    const left_out = [
      { serial: 'SN-1', code: 'taken', reason: 'Es de Monitor demo', other_product: null },
      { serial: 'RAM-1', code: 'taken', reason: 'Es de Memoria demo', other_product: 'Memoria demo 8 GB' },
    ];
    const columns = [fileColumn({ found: 9, enters: 7, waiting: 9, left_out })];
    api.post.mockResolvedValueOnce(answer(columns)).mockResolvedValueOnce(answer(columns, true));
    await choose(TXT);

    expect(await screen.findByText('Así quedaría. Todavía no se guardó nada')).toBeInTheDocument();
    expect(screen.getByText('EAN 7790000000017 · Compra P-1210 · 9 en el archivo')).toBeInTheDocument();
    expect(screen.getByText('1 ya estaba cargada: SN-1')).toBeInTheDocument();
    expect(screen.getByText('1 está en otro producto: RAM-1, Memoria demo 8 GB')).toBeInTheDocument();
    expect(screen.getByText('Suma 7 al stock. Había 9 unidades sin serie: quedan 2, que no se venden.')).toBeInTheDocument();
    expect(sent()).toMatchObject({ item_id: '501', save: 'false', choices: '{}' });
    expect(sent().file.name).toBe('series-monitor.txt');
    expect(sent()).not.toHaveProperty('pedido_id');

    await userEvent.click(screen.getByRole('button', { name: 'Cargar 7 series' }));
    expect(await screen.findByText('Se cargaron 7 series en 1 producto')).toBeInTheDocument();
    expect(sent().save).toBe('true');
    expect(screen.getByText('Siguen sin serie 2 unidades')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Subir otro archivo' }));
    expect(screen.getByText('Elegí el TXT')).toBeInTheDocument();
    expect(screen.getByText(/2 unidades sin serie/)).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledTimes(2);
  });

  it('several products: each one says what goes in, and the wrong ones do not stop the rest', async () => {
    open('modo=excel');
    await userEvent.click(await screen.findByRole('checkbox', { name: /Subida múltiple/ }));
    api.post.mockResolvedValue(answer(severalProducts()));
    await choose(EXCEL);
    expect(await screen.findByText('6 columnas, 195 series')).toBeInTheDocument();
    expect(sent()).not.toHaveProperty('item_id');
    expect(within(row('Monitor demo 24" IPS')).getByText('Entran 47')).toBeInTheDocument();
    const memory = within(row('Memoria demo 8 GB'));
    expect(memory.getByText(/2 perdieron dígitos en Excel/)).toBeInTheDocument();
    expect(memory.getByText(/Entran 3 que son números: si empezaban con cero/)).toBeInTheDocument();
    expect(memory.getByText(/Entra 1 que GBP tiene en otro producto o ya salida/)).toBeInTheDocument();
    expect(within(row('Disco demo 480 GB')).getByText(/^Sobran 5/)).toBeInTheDocument();
    expect(within(row('EAN sin producto')).getByText('No entra ninguna')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cargar 145 series' })).toBeEnabled();
    expect(screen.getByText('Quedan 50 afuera: después las podés bajar con el motivo.')).toBeInTheDocument();
  });

  it('asks which product and which purchase, and keeps both answers', async () => {
    open('modo=excel&multiple=1&compra=7');
    api.post.mockResolvedValue(answer(severalProducts()));
    await choose(EXCEL);
    await userEvent.click(await screen.findByRole('button', { name: 'Teclado demo blanco' }));
    await waitFor(() => expect(sent().choices).toBe('{"4":{"item_id":602}}'));
    await userEvent.click(await screen.findByRole('button', { name: 'Compra P-1210, Otro Proveedor SA: faltan 6' }));
    await waitFor(() => expect(JSON.parse(sent().choices)).toEqual({ 4: { item_id: 602 }, 5: { pedido_id: 8 } }));
    expect(sent().pedido_id).toBe('7');
    expect(sent().save).toBe('false');
  });

  it('nothing can change while it is being saved', async () => {
    open('modo=excel&multiple=1');
    let finish;
    api.post.mockResolvedValueOnce(answer(severalProducts())).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    await choose(EXCEL);
    await userEvent.click(await screen.findByRole('button', { name: 'Cargar 145 series' }));
    for (const name of ['Cambiar archivo', 'Teclado demo blanco', 'Cancelar']) expect(screen.getByRole('button', { name })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /Subida múltiple/ })).toBeDisabled();
    finish(answer(severalProducts(), true));
    expect(await screen.findByText(/47 de Monitor demo 24" IPS y 98/)).toBeInTheDocument();
  });

  it('nothing to load cannot be loaded, and what stayed out can be downloaded', async () => {
    open('modo=excel&multiple=1');
    const blocked = severalProducts()[3];
    api.post.mockResolvedValueOnce(answer([blocked]));
    await choose(EXCEL);
    expect(await screen.findByRole('button', { name: 'Cargar 0 series' })).toBeDisabled();

    const columns = severalProducts();
    api.post.mockResolvedValueOnce(answer(columns)).mockResolvedValueOnce(answer(columns, true));
    await choose(EXCEL);
    await userEvent.click(await screen.findByRole('button', { name: 'Cargar 145 series' }));
    expect(await screen.findByText(/47 de Monitor demo 24" IPS y 98 de Memoria demo 8 GB/)).toBeInTheDocument();
    expect(screen.getByText(/3 de Monitor demo 24" IPS, 2 de Memoria demo 8 GB y 15 de Disco demo 480 GB/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Bajar las 50 con el motivo' }));
    await waitFor(() => expect(openBlob).toHaveBeenCalledWith(expect.any(Blob), { filename: 'series-que-quedaron-afuera.xlsx' }));
    const { read, utils } = await import('xlsx');
    const bytes = await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.readAsArrayBuffer(openBlob.mock.calls[0][0]);
    });
    const rows = utils.sheet_to_json(read(bytes).Sheets['Quedaron afuera']);
    expect(rows).toHaveLength(50);
    expect(rows[3]).toEqual({ EAN: '7790000000031', Producto: 'Memoria demo 8 GB', Serie: '1,23457E+17', Motivo: 'Perdió dígitos en Excel' });
  });

  it('a file that cannot be read says why, and a lost answer does not say it failed', async () => {
    open('modo=excel&multiple=1');
    api.post.mockRejectedValueOnce({ response: { status: 409, data: { error: { message: 'No se pudo leer el Excel.' } } } });
    await choose(EXCEL);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo leer el Excel.');
    api.post.mockResolvedValueOnce(answer([fileColumn({ found: 1, enters: 1, waiting: 1 })])).mockRejectedValueOnce(new Error('Network Error'));
    await choose(EXCEL);
    await userEvent.click(await screen.findByRole('button', { name: 'Cargar 1 serie' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('no sabemos si se guardó');
  });

  it('the answer of the file before does not replace the one of the last', async () => {
    open('modo=excel&multiple=1');
    let answerFirst;
    api.post
      .mockImplementationOnce(() => new Promise((resolve) => { answerFirst = resolve; }))
      .mockResolvedValueOnce(answer([fileColumn({ found: 2, enters: 2, waiting: 2 })]));
    await choose(EXCEL);
    await choose(new File(['y'], 'otro.xlsx'));
    expect(await screen.findByRole('button', { name: 'Cargar 2 series' })).toBeEnabled();
    answerFirst(answer(severalProducts()));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.getByRole('button', { name: 'Cargar 2 series' })).toBeEnabled();
  });

  it('gives an example of each kind', async () => {
    open('modo=excel&multiple=1');
    await userEvent.click(await screen.findByRole('button', { name: 'Bajar un ejemplo' }));
    expect(api.get).toHaveBeenCalledWith('/serial-units/file-example', { params: { multiple: true }, responseType: 'blob' });
    expect(openBlob).toHaveBeenCalledWith('the example', { filename: 'ejemplo-series-varios-productos.xlsx' });
    await userEvent.click(screen.getByRole('button', { name: 'Subir un TXT' }));
    await userEvent.click(screen.getByRole('button', { name: 'Bajar un ejemplo' }));
    expect(openBlob).toHaveBeenLastCalledWith(expect.any(Blob), { filename: 'ejemplo-series.txt' });
  });
});
