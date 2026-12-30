/** The product's prices with "Costos TP" of Publicaciones ML on: each markup over the Costo TP and over the costo SI. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import ProductPrices from './ProductPrices';
import { priceOf } from './priceTestUtils';
import { preciosAPI } from '../../services/api';
import { PRODUCTO, PRODUCTO_CON_SELL_IN_OUT } from './ProductPrices.fixtures';

vi.mock('../../services/api', () => ({
  preciosAPI: { obtenerProducto: vi.fn(), tipoCambioActual: vi.fn(() => Promise.resolve({ data: { venta: 1000 } })) },
  offsetsGananciaAPI: { vigentes: vi.fn(() => Promise.resolve({ data: [] })), grupoFiltros: vi.fn(() => Promise.resolve({ data: [] })) },
}));

const COSTO_TP = { estado: 'ok', amount: 50, currency: 'USD', tipo_cambio: 1400, costo_ars: 70000, es_lista_gbp: false };
const facts = () => screen.getByRole('group', { name: 'Referencias del producto' });

beforeEach(() => preciosAPI.obtenerProducto.mockResolvedValue({ data: PRODUCTO }));

describe('ProductPrices with the Costo TP', () => {
  it('shows both markups of a price and where the cost comes from', async () => {
    render(<ProductPrices productItemId={4101} showCost costoTp={COSTO_TP} />);
    const clasica = await priceOf('Clásica');
    // The same net price: 1,184 x 61.000 (costo SI) / 70.000 (Costo TP) - 1.
    expect(clasica.querySelector('[data-col="markup-tp"]')).toHaveTextContent('s/ TP 3,18%');
    expect(clasica.querySelector('[data-col="markup"]')).toHaveTextContent('s/ SI 18,40%');
    expect(facts()).toHaveTextContent('Costo TPUSD 50,00 $ 70.000,00 · lista TP-Link de hoy, dólar $ 1.400,00');
    expect(screen.getByText(/El markup que fijás/)).toBeInTheDocument();
  });

  it('adds the sell out over each cost, in the ML list and in the PVP', async () => {
    preciosAPI.obtenerProducto.mockResolvedValue({ data: PRODUCTO_CON_SELL_IN_OUT });
    render(<ProductPrices productItemId={4101} showCost costoTp={COSTO_TP} />);
    const clasica = await priceOf('Clásica');
    // The net with sell out the backend left over the costo SI, over the Costo TP: 1,288 x 61.000 / 70.000 - 1.
    expect(clasica.querySelector('[data-col="markup-tp-sell-in-out"]')).toHaveTextContent('12,24%');
    expect(clasica.querySelector('[data-col="markup-sell-in-out"]')).toHaveTextContent('28,80%');
    const pvp = await priceOf('PVP clásica');
    expect(pvp.querySelector('[data-col="markup-tp-sell-in-out"]')).toHaveTextContent('13,29%'); // 1,30
    expect(clasica).toHaveTextContent('s/ TP c/ SO');
    expect(clasica).toHaveTextContent('s/ SI c/ SO');
  });

  it('without sell out it says so instead of a figure', async () => {
    render(<ProductPrices productItemId={4101} showCost costoTp={COSTO_TP} />);
    const clasica = await priceOf('Clásica');
    expect(clasica.querySelector('[data-col="markup-tp-sell-in-out"]')).toHaveTextContent(/^sin sell out$/);
    expect(clasica.querySelector('[data-col="markup-sell-in-out"]')).toHaveTextContent(/^sin sell out$/);
  });

  it('a product without Costo TP says so and keeps its markup over the costo SI', async () => {
    render(<ProductPrices productItemId={4101} showCost costoTp={{ estado: 'sin_costo' }} />);
    const clasica = await priceOf('Clásica');
    expect(clasica.querySelector('[data-col="markup-tp"]')).toBeNull();
    expect(clasica.querySelector('[data-col="markup"]')).toHaveTextContent('s/ SI 18,40%');
    expect(facts()).toHaveTextContent('Costo TPsin costo TP');
  });

  it.each([
    ['the tick is off', { showCost: true }],
    ['the user does not see the costs', { showCost: false, costoTp: COSTO_TP }],
  ])('shows nothing of it when %s', async (_, props) => {
    const { container } = render(<ProductPrices productItemId={4101} {...props} />);
    await priceOf('Clásica');
    expect(container.querySelector('[data-col="markup-tp"]')).toBeNull();
    expect(facts()).not.toHaveTextContent('Costo TP');
    expect(screen.queryByText(/El markup que fijás/)).not.toBeInTheDocument();
  });

  it.each([
    ['no_leido', '—', /No se pudo leer el costo TP/],
    ['por_variacion', 'por variación', /productos distintos/],
  ])('says why there is no single Costo TP (%s)', async (estado, label, title) => {
    render(<ProductPrices productItemId={4101} showCost costoTp={{ estado }} />);
    expect(await screen.findByTitle(title)).toHaveTextContent(label);
  });
});
