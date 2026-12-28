/** Config Operaciones → Precios Envío: what we charge for a shipment, by zone and size. Invented prices. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import api from '../services/api';
import { toLocalDateString } from '../utils/dateUtils';
import TabPreciosEnvio from './TabPreciosEnvio';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));

const none = { chico: null, mediano: null, grande: null };
const cell = (price, extra = {}) => ({ price, valid_from: '2026-12-01', next_price: null, next_from: null, ...extra });
const ZONES = [
  {
    zone: 'CABA',
    prices: { ...none, chico: cell('4500.00'), mediano: cell('6500.00', { next_price: '7000.00', next_from: '2099-01-04' }) },
    cost_min: '2900.00',
    cost_max: '3400.00',
  },
  { zone: 'Cordón 1', prices: none, cost_min: '3500.00', cost_max: '3500.00' },
  { zone: 'Cordón 2', prices: none, cost_min: null, cost_max: null },
  { zone: 'Cordón 3', prices: none, cost_min: null, cost_max: null },
];

const open = async () => {
  render(<TabPreciosEnvio />);
  await screen.findByText('CABA');
};
const field = (name) => screen.getByRole('spinbutton', { name });
const type = (name, value) => fireEvent.change(field(name), { target: { value } });
const save = () => fireEvent.click(screen.getByRole('button', { name: 'Guardar todo' }));

describe('Precios Envío', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue({ data: { zones: ZONES } });
    api.put.mockResolvedValue({ data: { zones: ZONES } });
  });

  it('shows the price of now, the one that comes and what the zone costs us', async () => {
    await open();
    expect(field('CABA, chico')).toHaveValue(4500);
    expect(field('CABA, grande')).toHaveValue(null);
    expect(screen.getByText(/7\.000.*desde/)).toBeInTheDocument();
    expect(screen.getByText(/2\.900.* a .*3\.400/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar todo' })).not.toBeInTheDocument();
  });

  it('saves only what changed, each zone from its date, today unless another is chosen', async () => {
    await open();
    type('CABA, chico', '4800');
    type('CABA, mediano', '6500'); // the same: nothing to save
    type('Cordón 1, grande', '14000.5');
    fireEvent.change(screen.getByLabelText('Los precios nuevos de Cordón 1 valen desde'), {
      target: { value: '2099-02-01' },
    });
    save();
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(api.put).toHaveBeenCalledWith('/config-operaciones/precios-envio', {
      prices: [
        { zone: 'CABA', size: 'chico', price: '4800', valid_from: toLocalDateString() },
        { zone: 'Cordón 1', size: 'grande', price: '14000.5', valid_from: '2099-02-01' },
      ],
    });
    expect(await screen.findByText('2 precios guardados')).toBeInTheDocument();
  });

  it('takes back a price that was waiting, with the one of now on its date', async () => {
    await open();
    fireEvent.change(screen.getByLabelText('Los precios nuevos de CABA valen desde'), { target: { value: '2099-01-04' } });
    expect(screen.queryByRole('button', { name: 'Guardar todo' })).not.toBeInTheDocument(); // nobody typed a price
    type('CABA, mediano', '6500.00');
    save();
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(api.put.mock.calls[0][1].prices).toEqual([
      { zone: 'CABA', size: 'mediano', price: '6500.00', valid_from: '2099-01-04' },
    ]);
  });

  it.each([['0'], ['-5'], ['']])('does not save a price of "%s"', async (value) => {
    await open();
    type('CABA, chico', value);
    save();
    expect(await screen.findByRole('alert')).toHaveTextContent('Precio inválido en CABA, chico');
    expect(api.put).not.toHaveBeenCalled();
  });

  it('a price typed and taken away where there was none is nothing to save', async () => {
    await open();
    type('Cordón 1, chico', '10');
    type('Cordón 1, chico', '');
    expect(screen.queryByRole('button', { name: 'Guardar todo' })).not.toBeInTheDocument();
  });

  it('a price after the one that waits is always saved: others may be waiting too', async () => {
    await open();
    fireEvent.change(screen.getByLabelText('Los precios nuevos de CABA valen desde'), { target: { value: '2099-01-20' } });
    type('CABA, mediano', '7000');
    save();
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(api.put.mock.calls[0][1].prices).toEqual([
      { zone: 'CABA', size: 'mediano', price: '7000', valid_from: '2099-01-20' },
    ]);
  });

  it('says why it was not saved, and keeps what was typed', async () => {
    api.put.mockRejectedValue({ response: { data: { detail: 'No tenés permiso' } } });
    await open();
    type('CABA, chico', '4800');
    save();
    expect(await screen.findByRole('alert')).toHaveTextContent('No tenés permiso');
    expect(field('CABA, chico')).toHaveValue(4800);
  });
});
