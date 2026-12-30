/**
 * vpf-metricas-canal-fe T2 (S1, S2, S5, S6, S10, C3, C4): the board's channel. Who sees which channel, what each
 * channel shows and hides (README table of the approved mockups), what the board is asked for and what the URL keeps.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { cleanup, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useLocation } from 'react-router-dom';
import { renderWithRouter } from '../test/renderWithRouter';
import MetricasML from './MetricasML';
import api, { productosAPI } from '../services/api';
import { BOARD_RESPONSE } from '../test/visual/metricasMlFixtures';
import { FUERA_BOARD_RESPONSE, TODO_BOARD_RESPONSE } from '../test/visual/metricasMlCanalFixtures';
import { seedTiendasOficiales, resetTiendasOficiales } from '../test/tiendasOficialesFixtures';

const ALL = [
  'ml_metricas.ver',
  'ml_metricas.ver_ganancia',
  'ventas_fuera.ver_metricas_pdf',
  'ventas_fuera.ver_ganancia',
  // metricas-vendedor-scope S3: cost and markup are permissions of their own; the full view holds all three.
  'ventas_fuera.ver_costo',
  'ventas_fuera.ver_markup',
  'ventas_fuera.subir_pdf',
];
const perms = vi.hoisted(() => ({ granted: [] }));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: perms.granted, tienePermiso: (code) => perms.granted.includes(code), cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

// The upload modal has its own tests (SubirPdfModal.test.jsx); here it only proves the board opens it, closes it and
// reloads after a finished upload.
vi.mock('../components/ventasFueraPdf/SubirPdfModal', () => ({
  default: ({ isOpen, onClose, onCargado }) =>
    isOpen ? (
      <div role="dialog" aria-label="Subir PDF de ventas por fuera">
        <button type="button" onClick={() => onCargado({ carga_id: 1 })}>
          Simular carga
        </button>
        <button type="button" onClick={onClose}>
          Cerrar
        </button>
      </div>
    ) : null,
}));

const answerFor = (params) => {
  if (params?.canal === 'fuera') return FUERA_BOARD_RESPONSE;
  if (params?.canal === 'todo') return TODO_BOARD_RESPONSE;
  return BOARD_RESPONSE;
};

beforeEach(() => {
  perms.granted = [...ALL];
  seedTiendasOficiales();
  api.get.mockReset();
  api.get.mockImplementation((url, config) => {
    if (url === '/ml-metricas/board') return Promise.resolve({ data: answerFor(config?.params) });
    if (url === '/ml-metricas/board/vendedores') return Promise.resolve({ data: RESUMEN_VENDEDORES });
    if (url === '/ml-metricas/board/clientes') return Promise.resolve({ data: CLIENTES });
    if (url === '/usuarios/pms') return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
});

afterAll(resetTiendasOficiales);

const RESUMEN_FILA = { operaciones: 1, unidades: 1, clientes: 1, consumidor_final_operaciones: 0, ventas_sin_iva: 100, ventas_con_iva: 121, costo: 50, total_gauss: 50, markup_pct: 100 };
const RESUMEN_VENDEDORES = { rows: [{ ...RESUMEN_FILA, vendedor: 'Vendedora Uno' }], total: { ...RESUMEN_FILA, vendedor: null } };
const CLIENTES = { rows: [], datos_desde: null, consumidor_final_operaciones: 0 };
const clientesCalls = () => api.get.mock.calls.filter(([url]) => url === '/ml-metricas/board/clientes');
const resumenCalls = () => api.get.mock.calls.filter(([url]) => url === '/ml-metricas/board/vendedores');
const boardCalls = () => api.get.mock.calls.filter(([url]) => url === '/ml-metricas/board');
const lastBoardParams = () => boardCalls().at(-1)[1].params;

function LocationProbe() {
  return <output data-testid="location">{useLocation().search}</output>;
}

const renderAt = (search = '') =>
  renderWithRouter(
    <>
      <MetricasML />
      <LocationProbe />
    </>,
    { initialEntries: [`/metricas-ml${search}`] },
  );
const location = () => screen.getByTestId('location').textContent;
const canalGroup = () => screen.queryByRole('group', { name: 'Canal' });

describe('MetricasML canal: who sees which channel (S5 / C4)', () => {
  it('with both permissions offers ML, Por fuera and Todo, ML first and chosen, and asks exactly what it asked before', async () => {
    await renderAt();

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    const group = await screen.findByRole('group', { name: 'Canal' });
    expect(within(group).getAllByRole('button').map((b) => b.textContent)).toEqual(['ML', 'Por fuera', 'Todo']);
    expect(within(group).getByRole('button', { name: 'ML' })).toHaveAttribute('aria-pressed', 'true');
    for (const key of ['canal', 'costo', 'empresas', 'vendedores']) expect(lastBoardParams()).not.toHaveProperty(key);
    expect(location()).toBe('');
  });

  it('a PDF-only viewer is locked to Por fuera: no selector, canal=fuera asked and written', async () => {
    perms.granted = ['ventas_fuera.ver_metricas_pdf'];
    await renderAt();

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect(boardCalls()[0][1].params).toMatchObject({ canal: 'fuera', costo: 'costo_d' });
    expect(canalGroup()).toBeNull();
    await waitFor(() => expect(location()).toBe('?canal=fuera'));
    expect(screen.queryByText(/No tenés permiso/)).not.toBeInTheDocument();
  });

  it('an ML-only viewer sees no selector and the board as always, even on a link to Por fuera', async () => {
    perms.granted = ['ml_metricas.ver', 'ml_metricas.ver_ganancia'];
    await renderAt('?canal=fuera');

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect(boardCalls()[0][1].params).not.toHaveProperty('canal');
    expect(canalGroup()).toBeNull();
    expect(await screen.findByRole('heading', { name: 'Métricas' })).toBeInTheDocument();
  });

  // One page (vpf-pdf-metricas L26 A): the heading never names a channel; the subtitle names the chosen view.
  it.each([
    ['?canal=ml', 'Mercado Libre'],
    ['?canal=fuera', 'Por fuera'],
    ['?canal=todo', 'Todo'],
  ])('on %s the heading is "Métricas" and the subtitle names the view (%s)', async (search, vista) => {
    await renderAt(search);

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    const heading = await screen.findByRole('heading', { level: 1 });
    expect(heading).toHaveTextContent(/^Métricas$/);
    expect(heading.nextElementSibling).toHaveTextContent(new RegExp(`^${vista}:`));
  });

  it('without either permission the page says so and asks nothing', async () => {
    perms.granted = [];
    await renderAt();

    expect(screen.getByText(/No tenés permiso para ver Métricas/)).toBeInTheDocument();
    expect(boardCalls()).toHaveLength(0);
  });

  it('a seller with no GBP seller linked sees why, not a generic "no permission" (metricas-vendedor-scope S2)', async () => {
    const SIN_LINK = 'Tu usuario no tiene un vendedor de GBP vinculado (Admin > Usuarios)';
    api.get.mockImplementation((url) =>
      url === '/ml-metricas/board' ? Promise.reject({ response: { status: 403, data: { detail: SIN_LINK } } }) : Promise.resolve({ data: {} }),
    );
    await renderAt('?canal=fuera');
    expect(await screen.findByText(SIN_LINK)).toBeInTheDocument();
    expect(screen.queryByText(/No tenés permiso para ver Métricas/)).not.toBeInTheDocument();
  });

  it('?canal=fuera opens Por fuera (the menu links there)', async () => {
    await renderAt('?canal=fuera');

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect(boardCalls()[0][1].params).toMatchObject({ canal: 'fuera', costo: 'costo_d' });
    expect(within(await screen.findByRole('group', { name: 'Canal' })).getByRole('button', { name: 'Por fuera' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('heading', { name: 'Métricas' })).toBeInTheDocument();
  });

  // vpf-pdf-metricas L26 (A): /dashboard-metricas-ml redirects to /metricas-ml?canal=ml.
  it('?canal=ml (the old ML dashboard redirect) opens ML for a viewer of both, with ML chosen in the selector', async () => {
    await renderAt('?canal=ml');

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect(boardCalls()[0][1].params).not.toHaveProperty('canal');
    const group = await screen.findByRole('group', { name: 'Canal' });
    expect(within(group).getByRole('button', { name: 'ML' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('a viewer with only the old dashboard permission (ventas_ml.ver_dashboard) lands on the ML board', async () => {
    perms.granted = ['ventas_ml.ver_dashboard'];
    await renderAt('?canal=ml');

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    for (const [, config] of boardCalls()) expect(config.params).not.toHaveProperty('canal');
    expect(canalGroup()).toBeNull();
    expect(screen.queryByText(/No tenés permiso/)).not.toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Métricas' })).toBeInTheDocument();
  });

  it('the old pair ver_dashboard + ver_ganancia sees the base margin but not the TP, ads, sell out nor falling-markup controls', async () => {
    perms.granted = ['ventas_ml.ver_dashboard', 'ventas_ml.ver_ganancia'];
    await renderAt();

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect((await screen.findAllByText('Total Gauss')).length).toBeGreaterThan(0);
    expect(screen.queryByText('Costos TP')).not.toBeInTheDocument();
    expect(screen.queryByText('Restar Ads de publicaciones')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Markup cayendo/ })).not.toBeInTheDocument();
    expect(screen.queryByText('Total c/ SO')).not.toBeInTheDocument();
    for (const [, config] of boardCalls()) {
      expect(config.params).not.toHaveProperty('costos_tp');
      expect(config.params).not.toHaveProperty('restar_publicidad');
    }
  });

  // A shared link sorted by a margin figure: the backend answers 403 to margin sorts for the old pair, so the board
  // never asks one and still renders.
  it.each(['markup', 'markup_delta', 'total_gauss'])('the old pair opening a link sorted by %s asks no margin sort and renders', async (key) => {
    perms.granted = ['ventas_ml.ver_dashboard', 'ventas_ml.ver_ganancia'];
    await renderAt(`?orden=${key}&dir=desc`);

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    for (const [, config] of boardCalls()) expect(config.params.sort).not.toBe(key);
    expect((await screen.findAllByText('Total Gauss')).length).toBeGreaterThan(0);
    expect(screen.queryByText(/No tenés permiso|Error al cargar/)).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(/^Métricas$/);
  });

  it('the same link keeps its margin sort for a viewer with the profit view (the link is read)', async () => {
    perms.granted = ['ml_metricas.ver', 'ml_metricas.ver_ganancia'];
    await renderAt('?orden=markup&dir=desc');

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect(boardCalls()[0][1].params.sort).toBe('markup');
  });

  it('the old pair is not offered the TP, sell out nor ads KPIs in "Indicadores"', async () => {
    perms.granted = ['ventas_ml.ver_dashboard', 'ventas_ml.ver_ganancia'];
    await renderAt();

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    await screen.findAllByText('Total Gauss');
    await userEvent.click(screen.getByRole('button', { name: /Indicadores/ }));
    // The picker's options are checkboxes named after their card.
    expect(screen.getByRole('checkbox', { name: 'Markup promedio' })).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Total Gauss' })).toBeInTheDocument();
    for (const name of ['Total TP', 'Cupones', 'Publicidad (ML Ads)']) {
      expect(screen.queryByRole('checkbox', { name })).not.toBeInTheDocument();
    }
  });

  it.each(['?canal=ml', '?canal=todo'])('a PDF-only viewer on %s lands on Por fuera and cannot pick ML', async (search) => {
    perms.granted = ['ventas_fuera.ver_metricas_pdf', 'ventas_fuera.ver_ganancia'];
    await renderAt(search);

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    for (const [, config] of boardCalls()) expect(config.params).toMatchObject({ canal: 'fuera' });
    expect(canalGroup()).toBeNull();
    expect(screen.queryByRole('button', { name: 'ML' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Todo' })).not.toBeInTheDocument();
    await waitFor(() => expect(location()).toBe('?canal=fuera'));
  });

  it('an ML-only viewer on ?canal=todo stays on ML and is offered neither Por fuera nor Todo', async () => {
    perms.granted = ['ml_metricas.ver', 'ml_metricas.ver_ganancia'];
    await renderAt('?canal=todo');

    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    for (const [, config] of boardCalls()) expect(config.params).not.toHaveProperty('canal');
    expect(canalGroup()).toBeNull();
    expect(screen.queryByRole('button', { name: 'Por fuera' })).not.toBeInTheDocument();
    await waitFor(() => expect(location()).toBe(''));
  });

  it('choosing Todo asks canal=todo with Costo D and writes it in the URL', async () => {
    await renderAt();
    const group = await screen.findByRole('group', { name: 'Canal' });

    await userEvent.click(within(group).getByRole('button', { name: 'Todo' }));

    await waitFor(() => expect(lastBoardParams()).toMatchObject({ canal: 'todo', costo: 'costo_d' }));
    expect(location()).toBe('?canal=todo');
  });

  it('Por fuera has no publication view: choosing it while grouped by publication goes by product', async () => {
    await renderAt('?agrupar=publication');
    const group = await screen.findByRole('group', { name: 'Canal' });

    await userEvent.click(within(group).getByRole('button', { name: 'Por fuera' }));

    await waitFor(() => expect(lastBoardParams()).toMatchObject({ canal: 'fuera', group_by: 'product' }));
    const agrupar = screen.getByRole('group', { name: 'Agrupar por' });
    expect(within(agrupar).getAllByRole('button').map((b) => b.textContent)).toEqual(['Producto', 'Agrupado']);
  });
});

describe('MetricasML canal: the controls of each channel (README table)', () => {
  it('Por fuera hides Tienda ML, Publicación, Publicidad, Costos TP and Por tipo de envío', async () => {
    await renderAt('?canal=fuera');
    await screen.findByRole('group', { name: 'Empresa' });

    expect(screen.queryByRole('group', { name: 'Filtrar por tienda oficial' })).toBeNull();
    expect(screen.queryByRole('group', { name: 'Filtrar por estado de publicación' })).toBeNull();
    expect(screen.queryByRole('group', { name: 'Publicidad' })).toBeNull();
    expect(screen.queryByText('Costos TP')).toBeNull();
    expect(screen.queryByRole('region', { name: 'Por tipo de envío' })).toBeNull();
    expect(screen.getByRole('group', { name: 'Costo por fuera' })).toBeInTheDocument();
  });

  it('Todo keeps the ML controls, says which ones filter ML only, and adds Costo, Empresa and Vendedor', async () => {
    await renderAt('?canal=todo');
    await screen.findByRole('group', { name: 'Empresa' });

    expect(screen.getByRole('group', { name: 'Filtrar por tienda oficial' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Publicidad' })).toBeInTheDocument();
    expect(screen.getByText('Costos TP')).toBeInTheDocument();
    expect(screen.getByText('Tienda ML:')).toBeInTheDocument();
    expect(screen.getByText('Publicación (solo ML):')).toBeInTheDocument();
    expect(screen.getByText('Solo resta en ventas ML.')).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Por tipo de envío' })).getByText('· solo ventas ML')).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Costo por fuera' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Vendedor: / })).toBeInTheDocument();
  });

  it('ML shows no Costo, Empresa, Vendedor nor Canal column (as today)', async () => {
    await renderAt();
    await screen.findByRole('group', { name: 'Canal' });

    expect(screen.queryByRole('group', { name: 'Costo por fuera' })).toBeNull();
    expect(screen.queryByRole('group', { name: 'Empresa' })).toBeNull();
    expect(screen.queryByRole('button', { name: /^Vendedor: / })).toBeNull();
    expect(screen.queryByRole('columnheader', { name: 'Canal' })).toBeNull();
    expect(screen.getByText('Tienda:')).toBeInTheDocument();
  });

  it('the cost selector asks costo=costo, keeps it in the URL and explains Costo D', async () => {
    await renderAt('?canal=fuera');
    const group = await screen.findByRole('group', { name: 'Costo por fuera' });
    expect(
      screen.getByText(/Costo D = Precio Costo × \(1 \+ Costo D %\), el % vigente a la fecha de cada venta \(Admin → Constantes Pricing\)/),
    ).toBeInTheDocument();

    await userEvent.click(within(group).getByRole('button', { name: 'Costo' }));

    await waitFor(() => expect(lastBoardParams()).toMatchObject({ canal: 'fuera', costo: 'costo' }));
    expect(location()).toBe('?canal=fuera&costo=costo');
  });

  it('the Empresa chips count each one\'s documents and filter by it', async () => {
    await renderAt('?canal=fuera');
    const group = await screen.findByRole('group', { name: 'Empresa' });

    expect(within(group).getByRole('button', { name: 'Todas · 152' })).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(within(group).getByRole('button', { name: 'Empresa Norte · 152' }));

    await waitFor(() => expect(lastBoardParams()).toMatchObject({ empresas: 'Empresa Norte' }));
    expect(location()).toContain('empresas=Empresa+Norte');
  });

  it('the Vendedor filter ticks one or several salespeople', async () => {
    await renderAt('?canal=todo');
    await userEvent.click(await screen.findByRole('button', { name: 'Vendedor: Todos los vendedores' }));

    await userEvent.click(screen.getByRole('checkbox', { name: /^Vendedor Dos/ }));

    await waitFor(() => expect(lastBoardParams()).toMatchObject({ canal: 'todo', vendedores: 'Vendedor Dos' }));
    expect(location()).toContain('vendedores=Vendedor+Dos');
    await userEvent.click(screen.getByRole('checkbox', { name: /^Vendedora Uno/ }));
    await waitFor(() => expect(lastBoardParams()).toMatchObject({ vendedores: 'Vendedor Dos,Vendedora Uno' }));
  });
});

describe('MetricasML canal: C5 additions', () => {
  it('Por fuera has the same single Vendedor filter as Todo (built on Marca): no chips, ticks several', async () => {
    await renderAt('?canal=fuera');
    await userEvent.click(await screen.findByRole('button', { name: 'Vendedor: Todos los vendedores' }));
    expect(screen.queryByRole('group', { name: 'Vendedores' })).toBeNull();

    await userEvent.click(screen.getByRole('checkbox', { name: 'Vendedora Uno · 96' }));
    await waitFor(() => expect(lastBoardParams()).toMatchObject({ canal: 'fuera', vendedores: 'Vendedora Uno' }));
    await userEvent.click(screen.getByRole('checkbox', { name: /^Vendedor Dos/ }));
    await waitFor(() => expect(lastBoardParams()).toMatchObject({ vendedores: 'Vendedora Uno,Vendedor Dos' }));
    expect(location()).toContain('vendedores=Vendedora+Uno%2CVendedor+Dos');
    expect(screen.getByRole('button', { name: 'Vendedor: 2 vendedores' })).toHaveTextContent('Vendedor2');
  });

  it('Por fuera shows "Costo (Costo D)" from rows[].costo, and its label follows the cost selector', async () => {
    await renderAt('?canal=fuera');
    expect(await screen.findByRole('columnheader', { name: 'Costo (Costo D)' })).toBeInTheDocument();
    expect(screen.getByText('$ 16.036.000,00')).toBeInTheDocument();

    await userEvent.click(within(screen.getByRole('group', { name: 'Costo por fuera' })).getByRole('button', { name: 'Costo' }));

    expect(await screen.findByRole('columnheader', { name: 'Costo (Costo)' })).toBeInTheDocument();
  });

  it('Todo shows no channel cost column (mockup 1)', async () => {
    await renderAt('?canal=todo');
    await screen.findByRole('columnheader', { name: 'Canal' });
    expect(screen.queryByText('$ 27.067.500,00')).toBeNull();
    expect(screen.queryByRole('columnheader', { name: /^Costo \(/ })).toBeNull();
  });

  it('Por fuera without ventas_fuera.ver_ganancia shows no cost column (S6)', async () => {
    perms.granted = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'ventas_fuera.ver_metricas_pdf'];
    await renderAt('?canal=fuera');
    await screen.findByText('Notebook de prueba 15" R7 16GB');
    expect(screen.queryByRole('columnheader', { name: /^Costo \(/ })).toBeNull();
  });
});

describe('MetricasML canal: table, alerts, freshness and upload', () => {
  it('Todo adds the Canal column; Por fuera does not', async () => {
    await renderAt('?canal=todo');
    expect(await screen.findByRole('columnheader', { name: 'Canal' })).toBeInTheDocument();
    expect(screen.getAllByText('ML + fuera').length).toBeGreaterThan(0);
  });

  it('"Sin producto (12)" filters the sin producto rows; ML has no such chip', async () => {
    await renderAt('?canal=fuera');
    const chip = await screen.findByRole('button', { name: /Sin producto \(12\)/ });

    await userEvent.click(chip);

    await waitFor(() => expect(lastBoardParams().alerts).toBe('sin_producto'));
    expect(location()).toContain('alertas=sin_producto');
  });

  it('ML keeps its three alerts and no Sin producto chip', async () => {
    await renderAt();
    const alerts = await screen.findByRole('group', { name: 'Alertas' });
    await waitFor(() => expect(within(alerts).getAllByRole('button')).toHaveLength(3));
    expect(within(alerts).queryByRole('button', { name: /Sin producto/ })).toBeNull();
  });

  it('Por fuera says the cheque surcharge left out and that it has no ML commission nor shipping', async () => {
    await renderAt('?canal=fuera');

    expect(await screen.findByText('Recargo cheque fuera de la venta: $ 412.300,50')).toBeInTheDocument();
    expect(screen.getByText('Por fuera no tiene comisión ML ni envío: Total Gauss = venta − costo.')).toBeInTheDocument();
  });

  it('says how many fuera lines have an unknown Venta (L21)', async () => {
    await renderAt('?canal=todo');

    expect(await screen.findByText(/3 líneas por fuera sin venta conocida/)).toBeInTheDocument();
  });

  it('Todo says the freshness of ML and of the last PDF; Por fuera the last PDF and its salesperson', async () => {
    await renderAt('?canal=todo');
    expect(await screen.findByText(/^ML hace 3 min · PDF \d\d\/11 \d\d:10$/)).toBeInTheDocument();
  });

  it('Por fuera says the last PDF and its salesperson', async () => {
    await renderAt('?canal=fuera');
    expect(await screen.findByText(/^último PDF: \d\d\/11 \d\d:10 · Vendedora Uno$/)).toBeInTheDocument();
  });

  it('"Subir PDF de ventas" shows only with ventas_fuera.subir_pdf', async () => {
    await renderAt('?canal=fuera');
    expect(await screen.findByRole('button', { name: /Subir PDF de ventas/ })).toBeInTheDocument();
  });

  it('"Subir PDF de ventas" opens the upload modal, a finished upload reloads the board and Cerrar closes it', async () => {
    await renderAt('?canal=fuera');
    await userEvent.click(await screen.findByRole('button', { name: /Subir PDF de ventas/ }));

    const dialog = await screen.findByRole('dialog', { name: 'Subir PDF de ventas por fuera' });
    const before = boardCalls().length;
    await userEvent.click(within(dialog).getByRole('button', { name: 'Simular carga' }));
    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(before));
    expect(lastBoardParams()).toMatchObject({ canal: 'fuera' });

    await userEvent.click(within(dialog).getByRole('button', { name: 'Cerrar' }));
    expect(screen.queryByRole('dialog', { name: 'Subir PDF de ventas por fuera' })).toBeNull();
  });

  it('without ventas_fuera.subir_pdf there is no upload button', async () => {
    perms.granted = ALL.filter((code) => code !== 'ventas_fuera.subir_pdf');
    await renderAt('?canal=fuera');
    await screen.findByRole('group', { name: 'Empresa' });
    expect(screen.queryByRole('button', { name: /Subir PDF de ventas/ })).toBeNull();
  });
});

describe('MetricasML canal: margin per channel (S6)', () => {
  it('Por fuera without ventas_fuera.ver_ganancia shows no Total Gauss column even if the answer says it may', async () => {
    perms.granted = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'ventas_fuera.ver_metricas_pdf'];
    await renderAt('?canal=fuera');

    await screen.findByRole('group', { name: 'Empresa' });
    await screen.findByText('Notebook de prueba 15" R7 16GB');
    expect(screen.queryByRole('columnheader', { name: /Total Gauss/ })).toBeNull();
    expect(screen.queryByRole('group', { name: 'Publicidad' })).toBeNull();
  });

  it('Por fuera shows each figure by its own permission: the markup alone, or Total Gauss without the markup alert', async () => {
    const base = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'ventas_fuera.ver_metricas_pdf'];
    perms.granted = [...base, 'ventas_fuera.ver_markup'];
    const { unmount } = await renderAt('?canal=fuera');
    expect((await screen.findAllByRole('columnheader', { name: /^Markup/ })).length).toBeGreaterThan(0);
    expect(screen.queryAllByRole('columnheader', { name: /Total Gauss/ })).toHaveLength(0);
    expect(screen.queryByRole('columnheader', { name: /^Costo \(/ })).toBeNull();
    expect(screen.getByRole('button', { name: /Markup cayendo/ })).toBeInTheDocument();
    unmount();

    perms.granted = [...base, 'ventas_fuera.ver_ganancia'];
    await renderAt('?canal=fuera');
    expect((await screen.findAllByRole('columnheader', { name: /Total Gauss/ })).length).toBeGreaterThan(0);
    expect(screen.queryAllByRole('columnheader', { name: /^Markup/ })).toHaveLength(0);
    expect(screen.queryByRole('button', { name: /Markup cayendo/ })).toBeNull();
  });

  it('Todo needs both: with ventas_fuera.ver_ganancia only, no margin; ML with ml_metricas.ver_ganancia keeps it', async () => {
    perms.granted = ['ml_metricas.ver', 'ventas_fuera.ver_metricas_pdf', 'ventas_fuera.ver_ganancia'];
    await renderAt('?canal=todo');
    await screen.findByRole('columnheader', { name: 'Canal' });
    expect(screen.queryByRole('columnheader', { name: /Total Gauss/ })).toBeNull();
  });

  it('ML with ml_metricas.ver_ganancia keeps its margin columns', async () => {
    perms.granted = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'ventas_fuera.ver_metricas_pdf'];
    await renderAt();
    expect(await screen.findByRole('columnheader', { name: /Total Gauss/ })).toBeInTheDocument();
  });
});

describe('MetricasML canal: Resumen por vendedor (vpf-vendedores-multi L1)', () => {
  it('Por fuera switches to one row per salesperson under the same filters, kept in the URL', async () => {
    await renderAt('?canal=fuera&vendedores=Vendedora+Uno');
    const vista = await screen.findByRole('group', { name: 'Vista' });
    expect(resumenCalls()).toHaveLength(0);

    await userEvent.click(within(vista).getByRole('button', { name: 'Por vendedor' }));

    expect(await screen.findByRole('table', { name: 'Resumen por vendedor' })).toBeInTheDocument();
    expect(resumenCalls().at(-1)[1].params).toMatchObject({ canal: 'fuera', costo: 'costo_d', vendedores: 'Vendedora Uno' });
    expect(screen.queryByRole('region', { name: /^Tablero de/ })).toBeNull();
    expect(location()).toContain('resumen=vendedores');
    await userEvent.click(within(vista).getByRole('button', { name: 'Detalle' }));
    expect(screen.queryByRole('table', { name: 'Resumen por vendedor' })).toBeNull();
    expect(location()).not.toContain('resumen=');
  });

  it('a link opens it, and ML and Todo have no such view', async () => {
    await renderAt('?canal=fuera&resumen=vendedores');
    expect(await screen.findByRole('table', { name: 'Resumen por vendedor' })).toBeInTheDocument();
    cleanup();
    await renderAt('?canal=todo&resumen=vendedores');
    await screen.findByRole('group', { name: 'Canal' });
    expect(screen.queryByRole('group', { name: 'Vista' })).toBeNull();
    expect(screen.queryByRole('table', { name: 'Resumen por vendedor' })).toBeNull();
  });
});

describe('MetricasML canal: Clientes (vpf-vendedores-multi PR2)', () => {
  it('Por fuera shows one row per customer under the same filters, kept in the URL', async () => {
    await renderAt('?canal=fuera&vendedores=Vendedora+Uno');
    const vista = await screen.findByRole('group', { name: 'Vista' });
    await userEvent.click(within(vista).getByRole('button', { name: 'Clientes' }));
    expect(await screen.findByRole('table', { name: 'Clientes' })).toBeInTheDocument();
    expect(clientesCalls().at(-1)[1].params).toMatchObject({ canal: 'fuera', vendedores: 'Vendedora Uno' });
    expect(screen.queryByRole('region', { name: /^Tablero de/ })).toBeNull();
    expect(location()).toContain('resumen=clientes');
    await userEvent.click(within(vista).getByRole('button', { name: 'Detalle' }));
    expect(screen.queryByRole('table', { name: 'Clientes' })).toBeNull();
    expect(location()).not.toContain('resumen=');
  });

  // Owner L4 (metricas-fuera-ranking-clientes): Daniela's "ranking por marcas" is this ranking filtered by brand.
  it("the ranking's own Marca filter is the page's: the customers rank by the chosen brands' purchases", async () => {
    await renderAt('?canal=fuera&resumen=clientes&marcas=MarcaUno');
    await screen.findByRole('table', { name: 'Clientes' });
    expect(clientesCalls().at(-1)[1].params).toMatchObject({ marcas: 'MarcaUno' });
    const filtro = screen.getByRole('group', { name: 'Filtrar el ranking por marca' });
    expect(within(filtro).getByRole('button', { name: /^Marca/ })).toHaveTextContent('Marca1');
    expect(screen.getByText('Solo compras de MarcaUno')).toBeInTheDocument();
    // Un-ticking it in the ranking clears the page filter: the address and the next request.
    await userEvent.click(within(filtro).getByRole('button', { name: /^Marca/ }));
    await userEvent.click(within(filtro).getByRole('checkbox', { name: 'MarcaUno' }));
    await waitFor(() => expect(location()).not.toContain('marcas='));
    await waitFor(() => expect(clientesCalls().at(-1)[1].params.marcas).toBeUndefined());
    expect(location()).toContain('resumen=clientes');
  });

  it("a salesperson's row of Resumen por vendedor opens its customers", async () => {
    await renderAt('?canal=fuera&resumen=vendedores');
    await userEvent.click(await screen.findByRole('cell', { name: 'Vendedora Uno' }));
    expect(await screen.findByRole('table', { name: 'Clientes' })).toBeInTheDocument();
    expect(clientesCalls().at(-1)[1].params).toMatchObject({ vendedores: 'Vendedora Uno' });
    expect(location()).toContain('resumen=clientes');
    expect(location()).toContain('vendedores=Vendedora+Uno');
  });
});

describe('MetricasML canal todo without the por fuera ganancia (S3)', () => {
  const SIN_GANANCIA_FUERA = ['ml_metricas.ver', 'ml_metricas.ver_ganancia', 'ventas_fuera.ver_metricas_pdf', 'ventas_fuera.ver_costo', 'ventas_fuera.ver_markup'];

  it('offers no Publicidad toggle in Todo (the API refuses it) and keeps it in ML', async () => {
    perms.granted = SIN_GANANCIA_FUERA;
    await renderAt('?canal=todo');
    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect(screen.queryByRole('group', { name: 'Publicidad' })).not.toBeInTheDocument();
    expect(lastBoardParams().restar_publicidad).toBeUndefined();

    cleanup();
    await renderAt('?canal=ml');
    expect(await screen.findByRole('group', { name: 'Publicidad' })).toBeInTheDocument();
  });

  it('a link sorting Todo by Total Gauss asks the default sort instead of a 403', async () => {
    perms.granted = SIN_GANANCIA_FUERA;
    await renderAt('?canal=todo&orden=total_gauss&dir=desc');
    await waitFor(() => expect(boardCalls().length).toBeGreaterThan(0));
    expect(boardCalls().every(([, config]) => config.params.sort !== 'total_gauss')).toBe(true);
  });
});

// Owner (30/12): "No entiendo porque está la card de cupones en ventas por fuera...": coupons are Mercado Libre's only.
describe('coupons per channel', () => {
  const CUPONES = BOARD_RESPONSE.kpis.cupones;
  const COLUMNAS = ['Total c/ SO y cupones', 'Markup c/ SO y cupones'];
  const strip = () => within(screen.getByRole('region', { name: 'Indicadores del período' }));
  const columnas = () => screen.queryAllByRole('columnheader', { name: /y cupones/ }).map((th) => th.textContent.trim());

  // Both columns saved as shown, and coupon figures in every answer: only the channel decides.
  beforeEach(() => {
    api.get.mockImplementation((url, config) => {
      if (url === '/ml-metricas/board') {
        const answer = answerFor(config?.params);
        return Promise.resolve({ data: { ...answer, kpis: { ...answer.kpis, cupones: CUPONES } } });
      }
      if (url === '/ml-publications/layouts/metricas') {
        return Promise.resolve({
          data: { columns: { visibility: { total_gauss_cupones: true, markup_cupones: true }, order: [] }, preset_activo_id: null },
        });
      }
      return Promise.resolve({ data: url === '/usuarios/pms' ? [] : {} });
    });
  });

  it.each(['ml', 'todo'])('canal=%s has the card, the columns and the sort', async (canal) => {
    await renderAt(`?canal=${canal}&orden=total_gauss_cupones&dir=desc`);

    await waitFor(() => expect(strip().getByText('Cupones')).toBeInTheDocument());
    await waitFor(() => expect(columnas()).toEqual(COLUMNAS));
    expect(lastBoardParams().sort).toBe('total_gauss_cupones');
    await userEvent.click(screen.getByRole('button', { name: /Indicadores/ }));
    expect(screen.getByRole('checkbox', { name: 'Cupones' })).toBeInTheDocument();
  });

  it.each(['total_gauss_cupones', 'markup_cupones'])('canal=fuera has none of them and never asks the saved sort %s', async (orden) => {
    await renderAt(`?canal=fuera&orden=${orden}&dir=desc`);

    await waitFor(() => expect(strip().getByText('Total Gauss')).toBeInTheDocument());
    await screen.findByRole('columnheader', { name: /Total c\/ SO/ });
    expect(strip().queryByText('Cupones')).not.toBeInTheDocument();
    expect(columnas()).toEqual([]);
    for (const [, config] of boardCalls()) expect(config.params.sort).not.toBe(orden);
    await userEvent.click(screen.getByRole('button', { name: /Indicadores/ }));
    expect(screen.queryByRole('checkbox', { name: 'Cupones' })).not.toBeInTheDocument();
  });

  it('switching to Por fuera leaves a coupon sort, and going back to ML shows the saved columns again', async () => {
    await renderAt('?orden=markup_cupones&dir=desc');
    await waitFor(() => expect(columnas()).toEqual(COLUMNAS));

    await userEvent.click(within(canalGroup()).getByRole('button', { name: 'Por fuera' }));
    await waitFor(() => expect(lastBoardParams().canal).toBe('fuera'));
    await waitFor(() => expect(columnas()).toEqual([]));
    const fuera = boardCalls().filter(([, config]) => config.params.canal === 'fuera');
    for (const [, config] of fuera) expect(config.params.sort).not.toBe('markup_cupones');

    await userEvent.click(within(canalGroup()).getByRole('button', { name: 'ML' }));
    await waitFor(() => expect(columnas()).toEqual(COLUMNAS));
  });
});
