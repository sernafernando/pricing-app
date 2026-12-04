/**
 * metricas-fuera-iva: Por fuera shows its prices WITHOUT VAT by default and a "Con IVA" button puts them with VAT.
 * Owner, verbatim: "métricas por fuera, debe verse por default los precios sin IVA y con un botón ponerlos con IVA,
 * pero la vista default debe verse sin IVA." The choice is kept per user on the server (the board's layout), Total
 * Gauss, costs and markup never change, and ML / Todo (no Venta without VAT) have no button.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { FUERA_BOARD_RESPONSE, FUERA_SIN_IVA, TODO_BOARD_RESPONSE } from '../test/visual/metricasMlCanalFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';
import { formatSignedMoney } from '../utils/ventasMlTone';

const ALL = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'ventas_fuera.ver_metricas_pdf', 'ventas_fuera.ver_ganancia', 'ventas_fuera.ver_costo', 'ventas_fuera.ver_markup'];
const perms = vi.hoisted(() => ({ granted: [] }));

vi.mock('../utils/ventasMlExport', async (importOriginal) => ({
  ...(await importOriginal()),
  exportMetricasCsv: vi.fn().mockResolvedValue(undefined),
}));
const { exportMetricasCsv } = await import('../utils/ventasMlExport');

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: perms.granted, tienePermiso: (code) => perms.granted.includes(code), cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const LAYOUT_URL = '/ml-publications/layouts/metricas';
let savedLayout;

const answerFor = (params) => {
  if (params?.canal === 'fuera') return FUERA_BOARD_RESPONSE;
  if (params?.canal === 'todo') return TODO_BOARD_RESPONSE;
  return BOARD_RESPONSE;
};

beforeEach(() => {
  perms.granted = [...ALL];
  exportMetricasCsv.mockClear();
  savedLayout = { columns: null, preset_activo_id: null };
  seedTiendasOficiales();
  api.get.mockReset();
  api.put.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/ml-metricas/board') return Promise.resolve({ data: answerFor(config?.params) });
    if (url === LAYOUT_URL) return Promise.resolve({ data: savedLayout });
    if (url === '/usuarios/pms') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  api.put.mockImplementation((url, body) => Promise.resolve({ data: body }));
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});

afterAll(resetTiendasOficiales);

const boardCalls = () => api.get.mock.calls.filter(([url]) => url === '/ml-metricas/board');
const layoutPuts = () => api.put.mock.calls.filter(([url]) => url === LAYOUT_URL);
const renderAt = (search = '') => renderWithRouter(<MetricasML />, { initialEntries: [`/metricas-ml${search}`] });
const ivaSwitch = () => screen.queryByRole('switch', { name: 'Con IVA' });
const strip = () => screen.getByRole('region', { name: 'Indicadores del período' });
const kpiCard = (label) => within(strip()).getByText(label, { selector: 'span' }).closest('div').parentElement;
const kpiValue = (label) => within(kpiCard(label)).getAllByText((_, el) => el.hasAttribute('data-kpi-value'))[0].textContent;
const table = () => screen.getByRole('table');
const chart = () => screen.getByRole('region', { name: /Ventas por día/ });
const [NOTEBOOK] = FUERA_BOARD_RESPONSE.rows;
const { kpis } = FUERA_BOARD_RESPONSE;

async function openFuera() {
  await renderAt('?canal=fuera');
  await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
  await screen.findByText(NOTEBOOK.title);
}

describe('Por fuera: sin IVA by default', () => {
  it('Facturado KPI, its subtitle and ticket, the column, the rows and the chart show the Venta without VAT', async () => {
    await openFuera();

    expect(ivaSwitch()).toHaveAttribute('aria-checked', 'false');
    expect(kpiValue('Facturado')).toBe(formatSignedMoney(FUERA_SIN_IVA.gross.value));
    expect(within(kpiCard('Facturado')).getByText('sin IVA · sin recargo cheque')).toBeInTheDocument();
    expect(within(kpiCard('Facturado')).getByText(formatSignedMoney(FUERA_SIN_IVA.ticket.value))).toBeInTheDocument();
    expect(within(table()).getByRole('columnheader', { name: /Facturado .* sin IVA/ })).toBeInTheDocument();
    expect(within(table()).getByText(formatSignedMoney(NOTEBOOK.gross_sin_iva))).toBeInTheDocument();
    expect(within(table()).queryByText(formatSignedMoney(NOTEBOOK.gross))).not.toBeInTheDocument();
    expect(within(chart()).getByText(/sin IVA/)).toBeInTheDocument();
    const highest = Math.max(...FUERA_SIN_IVA.gross.series);
    expect(within(chart()).getByLabelText(new RegExp(`: ${formatSignedMoney(highest).replace(/[$.]/g, '\\$&')}$`))).toBeInTheDocument();
  });

  it('the sin producto lines amount is the one without VAT', async () => {
    await openFuera();

    expect(screen.getByText(/líneas sin producto \(sin IVA\)/)).toBeInTheDocument();
    expect(screen.getByText(formatSignedMoney(FUERA_SIN_IVA.sin_producto_monto))).toBeInTheDocument();
    expect(screen.queryByText(formatSignedMoney(kpis.fuera.sin_producto.monto))).not.toBeInTheDocument();
  });

  it('the Facturado sort (the default one) asks the board for the Venta without VAT', async () => {
    await openFuera();

    expect(boardCalls().map(([, config]) => config.params.sort)).toEqual(boardCalls().map(() => 'gross_sin_iva'));
  });
});

describe('Por fuera: the Con IVA button', () => {
  it('turns every Venta figure to its value with VAT, keeps Total Gauss and markup, and saves the choice on the server', async () => {
    const user = userEvent.setup();
    await openFuera();
    const totalGauss = kpiValue('Total Gauss');
    const markup = kpiValue('Markup promedio');

    await user.click(ivaSwitch());

    expect(ivaSwitch()).toHaveAttribute('aria-checked', 'true');
    expect(kpiValue('Facturado')).toBe(formatSignedMoney(kpis.gross.value));
    expect(within(kpiCard('Facturado')).getByText('con IVA · sin recargo cheque')).toBeInTheDocument();
    expect(within(table()).getByRole('columnheader', { name: /Facturado .* con IVA/ })).toBeInTheDocument();
    expect(within(table()).getByText(formatSignedMoney(NOTEBOOK.gross))).toBeInTheDocument();
    expect(within(chart()).getByText(/con IVA/)).toBeInTheDocument();
    expect(screen.getByText(formatSignedMoney(kpis.fuera.sin_producto.monto))).toBeInTheDocument();
    expect([kpiValue('Total Gauss'), kpiValue('Markup promedio')]).toEqual([totalGauss, markup]);
    expect(within(table()).getByText(formatSignedMoney(NOTEBOOK.total_gauss))).toBeInTheDocument();
    // Sorted by Facturado, the board is asked again ordered by the figure with VAT.
    await waitFor(() => expect(boardCalls().at(-1)[1].params.sort).toBe('gross'));
    await waitFor(() => expect(layoutPuts().length).toBeGreaterThan(0));
    expect(layoutPuts().at(-1)[1].columns.opciones).toEqual({ con_iva: true });
  });

  it('a saved Con IVA opens the view with VAT', async () => {
    savedLayout = { columns: { visibility: {}, order: [], opciones: { con_iva: true } }, preset_activo_id: null };
    await openFuera();

    await waitFor(() => expect(ivaSwitch()).toHaveAttribute('aria-checked', 'true'));
    expect(kpiValue('Facturado')).toBe(formatSignedMoney(kpis.gross.value));
  });
});

describe('Por fuera waits for the saved VAT choice before its first board', () => {
  // Review advisory on #2432 (R3-initial-sort-before-layout): with Con IVA saved, the first board went out sorted
  // without VAT and rendered sin IVA, then a second one flashed the view once the layout answered.
  const layoutLater = () => {
    let answer;
    const pending = new Promise((resolve) => { answer = resolve; });
    api.get.mockImplementation((url, config) => {
      if (url === '/ml-metricas/board') return Promise.resolve({ data: answerFor(config?.params) });
      if (url === LAYOUT_URL) return pending;
      return Promise.resolve({ data: {} });
    });
    return answer;
  };
  const tick = () => act(() => new Promise((resolve) => setTimeout(resolve, 50)));

  it('a saved Con IVA: exactly one board request, sorted with VAT, and never a sin IVA render', async () => {
    const answerLayout = layoutLater();
    await renderAt('?canal=fuera');
    await tick();

    expect(boardCalls()).toHaveLength(0);
    expect(screen.queryByText(/sin IVA/)).not.toBeInTheDocument();

    await act(async () => answerLayout({ data: { columns: { visibility: {}, order: [], opciones: { con_iva: true } }, preset_activo_id: null } }));
    await screen.findByText(NOTEBOOK.title);
    await tick();

    expect(boardCalls().map(([, config]) => config.params.sort)).toEqual(['gross']);
    expect(within(kpiCard('Facturado')).getByText('con IVA · sin recargo cheque')).toBeInTheDocument();
    expect(screen.queryByText(/sin IVA ·/)).not.toBeInTheDocument();
  });

  it('a failed layout load falls back to sin IVA', async () => {
    api.get.mockImplementation((url, config) => {
      if (url === '/ml-metricas/board') return Promise.resolve({ data: answerFor(config?.params) });
      if (url === LAYOUT_URL) return Promise.reject(new Error('offline'));
      return Promise.resolve({ data: {} });
    });
    await openFuera();

    expect(boardCalls().map(([, config]) => config.params.sort)).toEqual(['gross_sin_iva']);
    expect(within(kpiCard('Facturado')).getByText('sin IVA · sin recargo cheque')).toBeInTheDocument();
  });

  it('ML never waits for the layout, nor asks again once it answers', async () => {
    const answerLayout = layoutLater();
    // A link with the board's params skips the remembered-preset wait (usePresetEntry): only the VAT choice could hold it.
    await renderAt('?canal=ml');
    await tick();

    // The board is asked while the layout is still pending (the table shows once its columns are known, as before).
    expect(boardCalls()).toHaveLength(1);

    await act(async () => answerLayout({ data: { columns: { visibility: {}, order: [], opciones: { con_iva: true } }, preset_activo_id: null } }));
    await tick();

    expect(boardCalls()).toHaveLength(1);
  });
});

describe('Por fuera: the unknown Venta chip', () => {
  // Verifier advisory on #2432: those lines' Venta is unknown WITH VAT only; their Venta without VAT is known and
  // counted, so the chip says nothing true in the default view.
  it('is hidden without VAT, where their Venta is known, and shows with VAT', async () => {
    const user = userEvent.setup();
    const withUnknown = { ...FUERA_BOARD_RESPONSE, kpis: { ...kpis, venta_desconocida_lineas: 3 } };
    api.get.mockImplementation((url) => {
      if (url === '/ml-metricas/board') return Promise.resolve({ data: withUnknown });
      if (url === LAYOUT_URL) return Promise.resolve({ data: savedLayout });
      return Promise.resolve({ data: {} });
    });
    await openFuera();

    expect(screen.queryByText(/líneas por fuera sin venta conocida/)).not.toBeInTheDocument();

    await user.click(ivaSwitch());

    expect(await screen.findByText('3 líneas por fuera sin venta conocida')).toBeInTheDocument();
  });
});

describe('Por fuera: the CSV follows the screen', () => {
  // Orchestrator decision on #2432: "The CSV must match the screen. The Por fuera export is sin IVA by default and
  // con IVA when the user's 'Con IVA' switch is on."
  const exportNow = async (user) => {
    exportMetricasCsv.mockClear();
    await user.click(screen.getByRole('button', { name: /Exportar CSV/ }));
    await waitFor(() => expect(exportMetricasCsv).toHaveBeenCalled());
    return exportMetricasCsv.mock.calls[0][0];
  };

  it('asks for the file without VAT by default and with VAT once the switch is on', async () => {
    const user = userEvent.setup();
    await openFuera();

    expect(await exportNow(user)).toMatchObject({ canal: 'fuera', con_iva: false, sort: 'gross_sin_iva' });

    await user.click(ivaSwitch());

    expect(await exportNow(user)).toMatchObject({ canal: 'fuera', con_iva: true, sort: 'gross' });
  });

  it.each([
    ['', BOARD_RESPONSE],
    ['?canal=todo', TODO_BOARD_RESPONSE],
  ])('%s: the export carries no VAT choice', async (search, response) => {
    const user = userEvent.setup();
    await renderAt(search);
    await screen.findByText(response.rows[0].title);

    expect(await exportNow(user)).not.toHaveProperty('con_iva');
  });
});

describe('ML and Todo have no Venta without VAT', () => {
  it.each([
    ['', BOARD_RESPONSE],
    ['?canal=todo', TODO_BOARD_RESPONSE],
  ])('%s: no button and the Facturado of always', async (search, response) => {
    await renderAt(search);
    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    await screen.findByText(response.rows[0].title);

    expect(ivaSwitch()).toBeNull();
    expect(screen.getByText(formatSignedMoney(response.kpis.gross.value))).toBeInTheDocument();
    expect(screen.queryByText(/sin IVA/)).not.toBeInTheDocument();
    expect(boardCalls().at(-1)[1].params.sort).not.toBe('gross_sin_iva');
  });
});
