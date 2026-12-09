/**
 * Ventas por fuera's "Marcas" view (metricas-fuera-ranking-marcas S1, Daniela D1 "ranking por marcas"): one row per
 * brand from `/ml-metricas/board/marcas` under the page's own filters, read-only, ranked. Venta follows the page's
 * "Con IVA" switch; cost, Total Gauss and markup only when the backend sends them; a brand's row opens its customers.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import MarcasResumen from './MarcasResumen';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const marca = (nombre, extra) => ({
  marca: nombre,
  unidades: 4,
  compras: 4,
  clientes: 2,
  devoluciones_unidades: 0,
  devoluciones_importe: 0,
  devoluciones_importe_con_iva: 0,
  ventas_sin_iva: 4000,
  ventas_con_iva: 4840,
  variacion_pct: 300,
  ultima_venta: '2026-09-15',
  top_clientes: ['CLIENTE B', 'CLIENTE A'],
  ...extra,
});
const RESPUESTA = {
  rows: [
    marca('MarcaUno'),
    marca('MarcaDos', { unidades: 10, ventas_sin_iva: 1000, ventas_con_iva: 1210, clientes: 1, variacion_pct: null, top_clientes: ['CLIENTE A'] }),
    marca('Sin marca', { unidades: 1, ventas_sin_iva: 0, ventas_con_iva: 0, clientes: 0, top_clientes: [] }),
  ],
  datos_desde: '2026-08-20',
};
const PARAMS = { canal: 'fuera', date_from: '2026-09-01', date_to: '2026-09-30' };

const tabla = () => screen.findByRole('table', { name: 'Marcas' });
const primeraColumna = () =>
  screen
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[0].textContent);

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: RESPUESTA });
});

describe('MarcasResumen', () => {
  it('asks the board for the brands under the page filters and ranks them by Venta', async () => {
    render(<MarcasResumen params={PARAMS} costo="costo_d" />);
    await tabla();
    expect(api.get).toHaveBeenCalledWith('/ml-metricas/board/marcas', { params: PARAMS });
    expect(primeraColumna()).toEqual(['1MarcaUno', '2MarcaDos', '3Sin marca']);
    const uno = screen.getAllByRole('row')[1];
    expect(within(uno).getByText('$ 4.000,00')).toBeInTheDocument();
    // Its share of the period's Venta: 4000 of 5000.
    expect(within(uno).getByText('80,0%')).toBeInTheDocument();
    expect(within(uno).getByText('CLIENTE B, CLIENTE A')).toBeInTheDocument();
    expect(screen.getByText('3 marcas')).toBeInTheDocument();
  });

  it('ranks by units when sorted by Unidades; the position stays with the brand on any other sort', async () => {
    render(<MarcasResumen params={PARAMS} costo="costo_d" />);
    await tabla();
    await userEvent.click(screen.getByRole('button', { name: /^Unidades/ }));
    expect(primeraColumna()[0]).toBe('1MarcaDos');
    await userEvent.click(screen.getByRole('button', { name: /^Clientes/ }));
    expect(primeraColumna()).toEqual(['2MarcaUno', '1MarcaDos', '3Sin marca']);
  });

  it('Venta and the total follow the Con IVA switch', async () => {
    render(<MarcasResumen params={PARAMS} costo="costo_d" conIva />);
    await tabla();
    expect(screen.getByRole('button', { name: /^Venta con IVA/ })).toBeInTheDocument();
    expect(within(screen.getAllByRole('row')[1]).getByText('$ 4.840,00')).toBeInTheDocument();
  });

  it('shows cost, Total Gauss and markup only when the backend sends them, each by its own permission', async () => {
    render(<MarcasResumen params={PARAMS} costo="costo_d" />);
    await tabla();
    expect(screen.queryByRole('button', { name: /^Costo/ })).toBeNull();
    api.get.mockResolvedValue({ data: { ...RESPUESTA, rows: RESPUESTA.rows.map((r) => ({ ...r, costo: 1, total_gauss: 2, markup_pct: 3 })) } });
    render(<MarcasResumen params={{ ...PARAMS, x: 1 }} costo="costo_d" ocultas={new Set(['markup'])} />);
    await screen.findByRole('button', { name: /^Costo/ });
    expect(screen.getByRole('button', { name: /^Total Gauss/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Markup/ })).toBeNull();
  });

  it("a brand's row opens its customers; Sin marca has none to open", async () => {
    const onMarca = vi.fn();
    render(<MarcasResumen params={PARAMS} costo="costo_d" onMarca={onMarca} />);
    await tabla();
    await userEvent.click(screen.getByRole('cell', { name: /MarcaDos/ }));
    expect(onMarca).toHaveBeenCalledWith('MarcaDos');
    await userEvent.click(screen.getByRole('cell', { name: /Sin marca/ }));
    expect(onMarca).toHaveBeenCalledTimes(1);
  });

  it('an empty period and a failed load say so', async () => {
    api.get.mockResolvedValueOnce({ data: { rows: [], datos_desde: null } });
    const { unmount } = render(<MarcasResumen params={PARAMS} costo="costo_d" />);
    expect(await screen.findByText('Sin ventas por fuera en el período')).toBeInTheDocument();
    unmount();
    api.get.mockRejectedValueOnce(new Error('boom'));
    render(<MarcasResumen params={PARAMS} costo="costo_d" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar el ranking de marcas');
  });
});
