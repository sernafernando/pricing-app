/** Setting a price over the Costo TP: the choice, what the save moves and its confirmation (Publicaciones ML). */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ProductPrices from './ProductPrices';
import { priceOf } from './priceTestUtils';
import { preciosAPI } from '../../services/api';
import { PRODUCTO } from './ProductPrices.fixtures';

vi.mock('../../services/api', () => ({
  preciosAPI: {
    obtenerProducto: vi.fn(),
    tipoCambioActual: vi.fn(() => Promise.resolve({ data: { venta: 1000 } })),
    calcularMarkup: vi.fn(),
    calcularPorMarkup: vi.fn(),
    alcance: vi.fn(),
    setRapido: vi.fn(() => Promise.resolve({ data: {} })),
    setCuota: vi.fn(() => Promise.resolve({ data: {} })),
  },
  offsetsGananciaAPI: { vigentes: vi.fn(() => Promise.resolve({ data: [] })), grupoFiltros: vi.fn(() => Promise.resolve({ data: [] })) },
}));

const COSTO_TP = { estado: 'ok', amount: 50, currency: 'USD', tipo_cambio: 1400, costo_ars: 70000, es_lista_gbp: false };
const TP = { store_id: 471846, nombre: 'TP-Link', es_tp: true, avisos: 1 };
const GAUSS = { store_id: 57997, nombre: 'Gauss', es_tp: false, avisos: 2 };
const alcance = (tiendas, extra = {}) => ({
  data: {
    listas: [4, 17, 14, 13, 23],
    tiendas,
    otras_tiendas: tiendas.filter((t) => !t.es_tp).reduce((n, t) => n + t.avisos, 0),
    web_transferencia: false,
    ...extra,
  },
});
const PERMISSIONS = { canEditClasica: true, canEditMlCuotas: true, canEditPvp: true };
const show = (props) =>
  render(<ProductPrices productItemId={4101} showCost costoTp={COSTO_TP} permissions={PERMISSIONS} {...props} />);
const chooser = () => screen.findByRole('radiogroup', { name: 'Calcular con' });

/** Opens the Clásica's editor in a mode, types and saves. */
async function fijar(user, modo, texto) {
  const celda = await priceOf('Clásica');
  await user.click(within(celda).getByRole('button', { name: modo === 'markup' ? 'Editar Clásica por markup' : 'Editar Clásica' }));
  const campo = within(celda).getByRole('textbox');
  const inicial = campo.value;
  await user.clear(campo);
  await user.type(campo, texto);
  await user.click(within(celda).getByRole('button', { name: 'Guardar' }));
  return inicial;
}

beforeEach(() => {
  vi.clearAllMocks();
  preciosAPI.obtenerProducto.mockResolvedValue({ data: PRODUCTO });
  preciosAPI.alcance.mockResolvedValue(alcance([TP, GAUSS]));
  preciosAPI.calcularPorMarkup.mockResolvedValue({ data: { precio: 129186, markup_real: 15 } });
  preciosAPI.calcularMarkup.mockImplementation(({ sobre_costo }) => Promise.resolve({ data: { markup: sobre_costo === 'tp' ? 15 : 34.67 } }));
});

describe('ProductPrices over the Costo TP', () => {
  it('a markup is worked out over the Costo TP and says every store it moves before saving', async () => {
    const user = userEvent.setup();
    show();
    expect(within(await chooser()).getByRole('radio', { name: /Costo TP/ })).toBeChecked();
    const inicial = await fijar(user, 'markup', '15');

    expect(inicial).toBe('3,18'); // the markup over the Costo TP, not the 18,40 over the costo SI
    expect(preciosAPI.calcularPorMarkup).toHaveBeenCalledWith(expect.objectContaining({ markup_objetivo: 15, sobre_costo: 'tp' }));
    const aviso = await screen.findByRole('alert');
    expect(preciosAPI.alcance).toHaveBeenCalledWith({ item_id: 4101, lista_tipo: 'web', tipo_cuota: 'clasica', recalcular_cuotas: true });
    expect(aviso).toHaveTextContent('$ 129.186,00');
    expect(within(aviso).getByRole('row', { name: /TP-Link/ })).toHaveTextContent(/s\/ Costo TP13,18%15,00%/);
    expect(within(aviso).getByRole('row', { name: /Gauss/ })).toHaveTextContent(/s\/ Costo SI218,40%34,67%/);
    expect(aviso).toHaveTextContent('También cambia el precio de lista de 2 avisos de Gauss.');
    expect(preciosAPI.setRapido).not.toHaveBeenCalled();

    await user.click(within(aviso).getByRole('button', { name: 'Cambiar en las dos tiendas' }));
    await waitFor(() =>
      expect(preciosAPI.setRapido).toHaveBeenCalledWith({
        item_id: 4101, precio: 129186, recalcular_cuotas: true, sobre_costo: 'tp', otras_tiendas_confirmadas: 2,
      }),
    );
  });

  it('a typed price that moves another store waits for the confirmation too, and can be cancelled', async () => {
    const user = userEvent.setup();
    preciosAPI.alcance.mockResolvedValue(alcance([TP, GAUSS, { store_id: null, nombre: 'Sin tienda', es_tp: false, avisos: 1 }], { web_transferencia: true }));
    show();
    await fijar(user, 'precio', '130000');
    const aviso = await screen.findByRole('alert');
    expect(aviso).toHaveTextContent('2 avisos de Gauss y 1 aviso sin tienda');
    expect(aviso).toHaveTextContent('Web Transferencia');
    expect(within(aviso).getByRole('button', { name: 'Cambiar en todas' })).toBeInTheDocument();
    await user.click(within(aviso).getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(preciosAPI.setRapido).not.toHaveBeenCalled();
  });

  it('a typed price only the TP store uses is saved at once, without a confirmation it did not give', async () => {
    const user = userEvent.setup();
    preciosAPI.alcance.mockResolvedValue(alcance([TP]));
    show();
    await fijar(user, 'precio', '130000');
    await waitFor(() =>
      expect(preciosAPI.setRapido).toHaveBeenCalledWith({ item_id: 4101, precio: 130000, recalcular_cuotas: true, sobre_costo: 'tp' }),
    );
  });

  it('a markup below zero in the other store is a warning as well', async () => {
    const user = userEvent.setup();
    preciosAPI.calcularMarkup.mockImplementation(({ sobre_costo }) => Promise.resolve({ data: { markup: sobre_costo === 'tp' ? 2 : -3 } }));
    show();
    await fijar(user, 'precio', '90000');
    expect(await screen.findByRole('alert')).toHaveTextContent('Markup negativo en Clásica s/ Costo SI: -3,00%');
    expect(preciosAPI.setRapido).not.toHaveBeenCalled();
  });

  it('a markup that could not be checked is asked about, never saved at once', async () => {
    const user = userEvent.setup();
    preciosAPI.alcance.mockResolvedValue(alcance([TP]));
    preciosAPI.calcularMarkup.mockRejectedValue(new Error('x'));
    show();
    await fijar(user, 'precio', '130000');
    const aviso = await screen.findByRole('alert');
    expect(aviso).toHaveTextContent('No se pudo calcular con qué markup queda');
    expect(preciosAPI.setRapido).not.toHaveBeenCalled();
    await user.click(within(aviso).getByRole('button', { name: 'Guardar precio' }));
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalled());
  });

  it('by markup too: says when the markup of the other stores could not be checked', async () => {
    const user = userEvent.setup();
    preciosAPI.calcularMarkup.mockRejectedValue(new Error('x'));
    show();
    await fijar(user, 'markup', '15');
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo calcular con qué markup queda');
  });

  it('clearing the price says what it moves', async () => {
    const user = userEvent.setup();
    show();
    await fijar(user, 'precio', '0');
    const aviso = await screen.findByRole('alert');
    expect(aviso).toHaveTextContent('Esto borra el precio');
    expect(aviso).toHaveTextContent('2 avisos de Gauss');
    expect(aviso).toHaveTextContent('También se borran los precios de 3, 6, 9 y 12 cuotas');
    expect(aviso).not.toHaveTextContent('se recalculan');
    await user.click(within(aviso).getByRole('button', { name: 'Borrar el precio' }));
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalledWith(expect.objectContaining({ precio: 0, otras_tiendas_confirmadas: 2 })));
  });

  it('saves the cuotas as the notice said, also when the setting changed meanwhile', async () => {
    const user = userEvent.setup();
    preciosAPI.obtenerProducto.mockResolvedValue({ data: { ...PRODUCTO, recalcular_cuotas_auto: false } });
    const { rerender } = show();
    await fijar(user, 'precio', '130000');
    const boton = await screen.findByRole('button', { name: 'Cambiar en las dos tiendas' });
    preciosAPI.obtenerProducto.mockResolvedValue({ data: { ...PRODUCTO, recalcular_cuotas_auto: true } });
    rerender(<ProductPrices productItemId={4101} showCost costoTp={COSTO_TP} permissions={PERMISSIONS} readAgain={1} />);
    await waitFor(() => expect(preciosAPI.obtenerProducto).toHaveBeenCalledTimes(2));
    await user.click(boton);
    expect(preciosAPI.alcance).toHaveBeenCalledWith(expect.objectContaining({ recalcular_cuotas: false }));
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalledWith(expect.objectContaining({ recalcular_cuotas: false })));
  });

  it('a cuota is sent as always plus the cost, and a publication of unknown list is said', async () => {
    const user = userEvent.setup();
    preciosAPI.alcance.mockResolvedValue(alcance([TP, GAUSS], { listas: [17], sin_lista: 1 }));
    show();
    const celda = await priceOf('3 cuotas');
    await user.click(within(celda).getByRole('button', { name: 'Editar 3 cuotas' }));
    await user.clear(within(celda).getByRole('textbox'));
    await user.type(within(celda).getByRole('textbox'), '130000');
    await user.click(within(celda).getByRole('button', { name: 'Guardar' }));
    expect(await screen.findByText(/no se sabe con seguridad la lista/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cambiar en las dos tiendas' }));
    await waitFor(() =>
      expect(preciosAPI.setCuota).toHaveBeenCalledWith({
        item_id: 4101, tipo_cuota: '3', precio: 130000, lista_tipo: 'web', sobre_costo: 'tp', otras_tiendas_confirmadas: 2,
      }),
    );
  });

  it('a Costo TP that arrives late closes the edit started over the costo SI', async () => {
    const user = userEvent.setup();
    const { rerender } = show({ costoTp: null });
    const celda = await priceOf('Clásica');
    await user.click(within(celda).getByRole('button', { name: 'Editar Clásica por markup' }));
    rerender(<ProductPrices productItemId={4101} showCost costoTp={COSTO_TP} permissions={PERMISSIONS} />);
    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument());
  });

  it('nothing is saved when what it moves could not be read', async () => {
    const user = userEvent.setup();
    preciosAPI.alcance.mockRejectedValue(new Error('x'));
    show();
    await fijar(user, 'precio', '130000');
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo leer qué publicaciones cambian');
    expect(preciosAPI.setRapido).not.toHaveBeenCalled();
  });

  it('over the costo SI it saves as always', async () => {
    const user = userEvent.setup();
    show();
    await user.click(within(await chooser()).getByRole('radio', { name: /Costo SI/ }));
    await fijar(user, 'precio', '130000');
    await waitFor(() => expect(preciosAPI.setRapido).toHaveBeenCalledWith({ item_id: 4101, precio: 130000, recalcular_cuotas: true }));
    expect(preciosAPI.alcance).not.toHaveBeenCalled();
    expect(preciosAPI.calcularMarkup).toHaveBeenCalledWith({ item_id: 4101, precio: 130000, pricelist_id: 4 });
  });

  it('without a Costo TP the option is off and says no other cost takes its place', async () => {
    show({ costoTp: { estado: 'sin_costo' } });
    const grupo = await chooser();
    expect(within(grupo).getByRole('radio', { name: /Costo TP/ })).toBeDisabled();
    expect(within(grupo).getByRole('radio', { name: /Costo SI/ })).toBeChecked();
    expect(screen.getByText(/No se usa otro costo en su lugar/)).toBeInTheDocument();
  });

  it.each([
    ['the tick is off', { costoTp: null }],
    ['the user does not see the costs', { showCost: false }],
    ['the user cannot write prices', { permissions: {} }],
  ])('offers no choice when %s', async (_, props) => {
    show(props);
    await priceOf('Clásica');
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument();
  });
});
