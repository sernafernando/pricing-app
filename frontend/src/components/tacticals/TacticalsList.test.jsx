/**
 * Tactical list by brand (owner, 2026-11-04, S7: "el tactical tiene que podersele cargar una marca adjunta para
 * después poder filtrar por marca"). Built from the pending design handoffs/diseno-tactical/listado-tacticals-PENDIENTE.html
 * on the final contract of GET /api/tacticals (handoffs/tactical-tarea.md, "Contrato final"); see tacticalsFixtures.js.
 */
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TacticalsList from './TacticalsList';
import { tacticalsAPI } from '../../services/tacticalsAPI';
import { CARGA_OFFSET, CARGAS_PENDIENTES, COBRANZA_FONDO, KPIS_COBRANZA, TACTICAL_BPS, TACTICAL_REBATE, pagina } from './tacticalsFixtures';

vi.mock('../../services/tacticalsAPI', () => ({
  tacticalsAPI: {
    listar: vi.fn(),
    cargasPendientes: vi.fn(),
    editar: vi.fn(),
    anular: vi.fn(),
    aprobar: vi.fn(),
    aprobarOffset: vi.fn(),
    cobrar: vi.fn(),
    deshacerCobro: vi.fn(),
    verificarCobro: vi.fn(),
    adjuntos: vi.fn(() => Promise.resolve({ data: [] })),
  },
}));

const BPS = TACTICAL_BPS;
const REBATE = TACTICAL_REBATE;

const MARCAS = ['HP', 'Lenovo', 'TP-Link'];

const filaDe = (nombre) => screen.getByRole('row', { name: new RegExp(nombre) });
const ultimaConsulta = () => tacticalsAPI.listar.mock.calls.at(-1)[0];

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2026, 10, 12, 10));
  tacticalsAPI.listar.mockResolvedValue({ data: pagina([BPS, REBATE], 2) });
  tacticalsAPI.cargasPendientes.mockResolvedValue({ data: { items: [] } });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('TacticalsList rows', () => {
  it('asks the current tacticals and shows one row per tactical, whose lines open and close', async () => {
    render(<TacticalsList marcas={MARCAS} />);

    expect(await screen.findByText('Tacticals BPS Noviembre Q1FY27')).toBeInTheDocument();
    expect(tacticalsAPI.listar).toHaveBeenCalledWith({ estado: 'vigentes', page: 1, page_size: 50 });
    expect(within(filaDe('Rebate HP Q1FY27')).getByText('ARS 1.240.000')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Ver las líneas de Tacticals BPS Noviembre Q1FY27' }));
    expect(screen.getByText('Líneas del tactical (3)')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Ocultar las líneas de Tacticals BPS Noviembre Q1FY27' }));
    expect(screen.queryByText('Líneas del tactical (3)')).not.toBeInTheDocument();
  });
});

describe('TacticalsList filters', () => {
  it('a filter change shows the loading message instead of the previous rows, and closes the open ones', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Ver las líneas de Tacticals BPS Noviembre Q1FY27' }));

    let responder;
    tacticalsAPI.listar.mockImplementation(() => new Promise((resolve) => (responder = resolve)));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Marca' }), 'HP');

    expect(screen.getByText('Cargando tacticals…')).toBeInTheDocument();
    expect(screen.queryByText('Tacticals BPS Noviembre Q1FY27')).not.toBeInTheDocument();
    responder({ data: pagina([BPS, REBATE]) });
    expect(await screen.findByRole('button', { name: 'Ver las líneas de Tacticals BPS Noviembre Q1FY27' })).toBeInTheDocument();
  });

  it('sends tipo, brand, state, dates and search, and Limpiar filtros goes back to the current ones', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');

    await userEvent.click(screen.getByRole('button', { name: 'Sell out' }));
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ tipo: 'sell_out' }));
    await userEvent.selectOptions(screen.getByLabelText('Marca'), 'HP');
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ tipo: 'sell_out', marca: 'HP' }));
    await userEvent.selectOptions(screen.getByLabelText('Moneda'), 'USD');
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ marca: 'HP', moneda: 'USD' }));
    await userEvent.click(screen.getByRole('button', { name: 'Anulados' }));
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ estado: 'anulados' }));
    await userEvent.type(screen.getByLabelText('Desde'), '2026-11-01');
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ desde: '2026-11-01' }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar por nombre o referencia' }), 'bps');
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ q: 'bps' }));

    await userEvent.click(screen.getByRole('button', { name: 'Limpiar filtros' }));
    await waitFor(() => expect(ultimaConsulta()).toEqual({ estado: 'vigentes', page: 1, page_size: 50 }));
    expect(screen.getByLabelText('Marca')).toHaveValue('');
    expect(screen.getByLabelText('Moneda')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Vigentes' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('filters by the kind of line the tactical holds and by a product its lines reach (SISO S1, S2)', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');

    const contiene = screen.getByLabelText('Contiene');
    expect(within(contiene).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Todas', 'Productos', 'Marca', 'Categoría', 'Factura',
    ]);
    await userEvent.selectOptions(contiene, 'Factura');
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ contiene: 'factura' }));
    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar por código o descripción' }), 'RE200');
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ contiene: 'factura', producto: 'RE200' }));

    await userEvent.click(screen.getByRole('button', { name: 'Limpiar filtros' }));
    await waitFor(() => expect(ultimaConsulta()).toEqual({ estado: 'vigentes', page: 1, page_size: 50 }));
    expect(screen.getByLabelText('Contiene')).toHaveValue('');
    expect(screen.getByRole('searchbox', { name: 'Buscar por código o descripción' })).toHaveValue('');
  });

  it('a filter change that leaves the same query keeps the list and its open rows', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    const buscar = screen.getByRole('searchbox', { name: 'Buscar por nombre o referencia' });
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');
    await userEvent.type(buscar, 'bps');
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ q: 'bps' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Ver las líneas de Tacticals BPS Noviembre Q1FY27' }));
    const pedidos = tacticalsAPI.listar.mock.calls.length;

    await userEvent.type(buscar, ' ');
    await new Promise((resolve) => setTimeout(resolve, 400));

    expect(screen.queryByText('Cargando tacticals…')).not.toBeInTheDocument();
    expect(screen.getByText('Líneas del tactical (3)')).toBeInTheDocument();
    expect(tacticalsAPI.listar).toHaveBeenCalledTimes(pedidos);
  });
});

describe('TacticalsList paging', () => {
  it('a reload that leaves the page past the end goes to the last page with tacticals', async () => {
    const muchos = Array.from({ length: 25 }, (_, i) => ({ ...REBATE, id: 100 + i, nombre: `Rebate ${i + 1}` }));
    tacticalsAPI.listar.mockImplementation(async ({ page }) => ({
      data: page === 1 ? pagina(muchos, 26) : pagina([{ ...REBATE, id: 200, nombre: 'Rebate 26' }], 26, 2),
    }));
    const { rerender } = render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Rebate 1');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: /filas/i }), '25');
    await userEvent.click(screen.getByRole('button', { name: /siguiente/i }));
    expect(await screen.findByText('Rebate 26')).toBeInTheDocument();

    tacticalsAPI.listar.mockImplementation(async ({ page }) => ({
      data: page === 1 ? pagina(muchos, 25) : pagina([], 25, 2),
    }));
    rerender(<TacticalsList marcas={MARCAS} version={1} />);

    expect(await screen.findByText('Rebate 1')).toBeInTheDocument();
    expect(ultimaConsulta()).toMatchObject({ page: 1, page_size: 25 });
  });

  it('a reload that leaves no tacticals at all goes back to the first page', async () => {
    const muchos = Array.from({ length: 25 }, (_, i) => ({ ...REBATE, id: 100 + i, nombre: `Rebate ${i + 1}` }));
    tacticalsAPI.listar.mockImplementation(async ({ page }) => ({
      data: page === 1 ? pagina(muchos, 26) : pagina([{ ...REBATE, id: 200, nombre: 'Rebate 26' }], 26, 2),
    }));
    const { rerender } = render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Rebate 1');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: /filas/i }), '25');
    await userEvent.click(screen.getByRole('button', { name: /siguiente/i }));
    expect(await screen.findByText('Rebate 26')).toBeInTheDocument();

    tacticalsAPI.listar.mockResolvedValue({ data: pagina([], 0) });
    rerender(<TacticalsList marcas={MARCAS} version={1} />);

    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ page: 1, page_size: 25 }));
    expect(await screen.findByText('mostrando 0-0 de 0')).toBeInTheDocument();
    expect(screen.getByText('No hay tacticals con estos filtros.')).toBeInTheDocument();
  });
});

describe('TacticalsList same query on a later page', () => {
  it('a trailing space in Buscar on page 2 keeps that page and its open rows', async () => {
    const muchos = Array.from({ length: 25 }, (_, i) => ({ ...REBATE, id: 100 + i, nombre: `Rebate ${i + 1}` }));
    tacticalsAPI.listar.mockImplementation(async ({ page }) => ({
      data: page === 1 ? pagina(muchos, 26) : pagina([{ ...REBATE, id: 200, nombre: 'Rebate 26' }], 26, 2),
    }));
    render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Rebate 1');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: /filas/i }), '25');
    await userEvent.click(screen.getByRole('button', { name: /siguiente/i }));
    await userEvent.click(await screen.findByRole('button', { name: 'Ver las líneas de Rebate 26' }));
    const pedidos = tacticalsAPI.listar.mock.calls.length;

    await userEvent.type(screen.getByRole('searchbox', { name: 'Buscar por nombre o referencia' }), ' ');
    await new Promise((resolve) => setTimeout(resolve, 400));

    expect(screen.getByRole('button', { name: 'Ocultar las líneas de Rebate 26' })).toBeInTheDocument();
    expect(tacticalsAPI.listar).toHaveBeenCalledTimes(pedidos);
  });

  it('changing the rows per page closes the open rows', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Ver las líneas de Tacticals BPS Noviembre Q1FY27' }));

    await userEvent.selectOptions(screen.getByRole('combobox', { name: /filas/i }), '25');

    expect(await screen.findByRole('button', { name: 'Ver las líneas de Tacticals BPS Noviembre Q1FY27' })).toBeInTheDocument();
  });
});

describe('TacticalsList empty and error', () => {
  it('says there are none under the filters', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([], 0) });
    render(<TacticalsList marcas={MARCAS} />);
    expect(await screen.findByText('No hay tacticals con estos filtros.')).toBeInTheDocument();
  });

  it('says the list could not be loaded', async () => {
    tacticalsAPI.listar.mockRejectedValue(new Error('500'));
    render(<TacticalsList marcas={MARCAS} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar los tacticals.');
  });
});

describe('TacticalsList row actions', () => {
  it('offers Renovar on the tacticals whose kind the user manages, and hands the tactical over', async () => {
    const onRenovar = vi.fn();
    render(<TacticalsList marcas={MARCAS} puedeGestionar={(tipo) => tipo === 'sell_out'} onRenovar={onRenovar} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');

    expect(within(filaDe('Rebate HP Q1FY27')).queryByRole('button', { name: /Acciones/ })).not.toBeInTheDocument();
    const acciones = within(filaDe('Tacticals BPS Noviembre Q1FY27')).getByRole('button', {
      name: 'Acciones de Tacticals BPS Noviembre Q1FY27',
    });
    expect(acciones).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(acciones);
    expect(acciones).toHaveAttribute('aria-expanded', 'true');
    await userEvent.click(screen.getByRole('menuitem', { name: 'Renovar' }));

    expect(onRenovar).toHaveBeenCalledWith(BPS);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('closes the menu with Escape, back on its button', async () => {
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} onRenovar={vi.fn()} />);
    const acciones = await screen.findByRole('button', { name: 'Acciones de Rebate HP Q1FY27' });

    await userEvent.click(acciones);
    expect(screen.getByRole('menuitem', { name: 'Editar' })).toHaveFocus();
    await userEvent.keyboard('{Escape}');

    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(acciones).toHaveFocus();
  });

  it('offers Editar on a live tactical only, before Renovar', async () => {
    const ANULADO = { ...REBATE, id: 4, nombre: 'Rebate anulado', estado: 'anulado' };
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([BPS, ANULADO], 2) });
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} onRenovar={vi.fn()} />);

    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));
    expect(screen.getAllByRole('menuitem').map((i) => i.textContent)).toEqual(['Editar', 'Renovar', 'Anular']);
    await userEvent.keyboard('{Escape}');
    await userEvent.click(screen.getByRole('button', { name: 'Acciones de Rebate anulado' }));
    expect(screen.getAllByRole('menuitem').map((i) => i.textContent)).toEqual(['Renovar']);
  });
});

describe('TacticalsList Editar opens the full edit (SISO S8)', () => {
  it('hands a tactical that is not collected to onEditar', async () => {
    const onEditar = vi.fn();
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} onRenovar={vi.fn()} onEditar={onEditar} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Editar' }));

    expect(onEditar).toHaveBeenCalledWith(BPS);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('opens only the safe fields dialog on a collected tactical', async () => {
    const COBRADO = { ...BPS, cobranza: COBRANZA_FONDO };
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([COBRADO, REBATE], 2) });
    const onEditar = vi.fn();
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} onRenovar={vi.fn()} onEditar={onEditar} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Editar' }));

    expect(onEditar).not.toHaveBeenCalled();
    expect(screen.getByRole('dialog', { name: 'Editar Tacticals BPS Noviembre Q1FY27' })).toBeInTheDocument();
  });
});

describe('TacticalsList Editar', () => {
  const abrirEditar = async () => {
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} onRenovar={vi.fn()} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Editar' }));
    return screen.getByRole('dialog', { name: 'Editar Tacticals BPS Noviembre Q1FY27' });
  };

  it('saves only what changed, closes and asks the list again', async () => {
    tacticalsAPI.editar.mockResolvedValue({ data: BPS });
    const dialogo = await abrirEditar();

    expect(within(dialogo).getByLabelText('Nombre')).toHaveValue('Tacticals BPS Noviembre Q1FY27');
    expect(within(dialogo).getByText('Ya usó 62 u · USD 12.760')).toBeInTheDocument();
    const fecha = within(dialogo).getByLabelText('Fecha hasta');
    await userEvent.clear(fecha);
    await userEvent.type(fecha, '2026-12-31');
    const tope = within(dialogo).getByLabelText('Tope de unidades de la línea 1');
    await userEvent.clear(tope);
    await userEvent.type(tope, '120');
    const pedidas = tacticalsAPI.listar.mock.calls.length;
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Guardar cambios' }));

    expect(tacticalsAPI.editar).toHaveBeenCalledWith(1, { fecha_hasta: '2026-12-31', lineas: [{ linea: 1, tope_unidades: 120 }] });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(tacticalsAPI.listar.mock.calls.length).toBeGreaterThan(pedidas);
  });

  it("shows the server's refusal inside the dialog and keeps it open", async () => {
    tacticalsAPI.editar.mockRejectedValue({
      response: { status: 422, data: { error: { message: 'Línea 1: el tope de unidades (10) no puede quedar debajo de lo ya usado (62)' } } },
    });
    const dialogo = await abrirEditar();
    const tope = within(dialogo).getByLabelText('Tope de unidades de la línea 1');
    await userEvent.clear(tope);
    await userEvent.type(tope, '10');
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Guardar cambios' }));

    expect(await within(dialogo).findByRole('alert')).toHaveTextContent('no puede quedar debajo de lo ya usado (62)');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('does not send a form it cannot read, and Escape closes without saving', async () => {
    const dialogo = await abrirEditar();
    await userEvent.clear(within(dialogo).getByLabelText('Nombre'));
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Guardar cambios' }));

    expect(within(dialogo).getByRole('alert')).toHaveTextContent('El nombre no puede quedar vacío.');
    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(tacticalsAPI.editar).not.toHaveBeenCalled();
  });
});

describe('TacticalsList Anular', () => {
  const abrirAnular = async (nombre) => {
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} onRenovar={vi.fn()} />);
    await userEvent.click(await screen.findByRole('button', { name: `Acciones de ${nombre}` }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Anular' }));
    return screen.getByRole('dialog', { name: `¿Anular ${nombre}?` });
  };

  it('says what voiding a sell out tactical reverses, sends the reason and asks the list again', async () => {
    tacticalsAPI.anular.mockResolvedValue({ data: { ...BPS, estado: 'anulado' } });
    const dialogo = await abrirAnular('Tacticals BPS Noviembre Q1FY27');

    expect(dialogo).toHaveTextContent('Sus campañas dejan de acreditar y se recalculan las ventas que alcanzaban.');
    expect(dialogo).toHaveTextContent('Esta acción no se puede deshacer.');
    await userEvent.type(within(dialogo).getByLabelText('Motivo (opcional)'), 'Cargado por error');
    const pedidas = tacticalsAPI.listar.mock.calls.length;
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Anular tactical' }));

    expect(tacticalsAPI.anular).toHaveBeenCalledWith(1, 'Cargado por error');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(tacticalsAPI.listar.mock.calls.length).toBeGreaterThan(pedidas);
  });

  it("says what voiding a sell in tactical reverses; without a reason it sends none", async () => {
    tacticalsAPI.anular.mockResolvedValue({ data: { ...REBATE, estado: 'anulado' } });
    const dialogo = await abrirAnular('Rebate HP Q1FY27');

    expect(dialogo).toHaveTextContent(
      'Sus bonos dejan de aplicarse y se anulan las compras que generaron: las ventas que tomaban pasan a las compras siguientes.',
    );
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Anular tactical' }));
    expect(tacticalsAPI.anular).toHaveBeenCalledWith(3, null);
  });

  it("shows the server's refusal inside the dialog; Cancelar voids nothing", async () => {
    tacticalsAPI.anular.mockRejectedValue({ response: { status: 409, data: { error: { message: 'El tactical ya está anulado' } } } });
    const dialogo = await abrirAnular('Rebate HP Q1FY27');
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Anular tactical' }));

    expect(await within(dialogo).findByRole('alert')).toHaveTextContent('El tactical ya está anulado');
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('while voiding, Cancelar and Escape wait for the answer', async () => {
    let responder;
    tacticalsAPI.anular.mockReturnValue(new Promise((resolve) => (responder = resolve)));
    const dialogo = await abrirAnular('Rebate HP Q1FY27');
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Anular tactical' }));

    expect(within(dialogo).getByRole('button', { name: 'Cancelar' })).toBeDisabled();
    await userEvent.keyboard('{Escape}');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    responder({ data: {} });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});

describe('TacticalsList Ver ventas', () => {
  it("hands each line's record to onVerLinea, and shows no button without it", async () => {
    const onVerLinea = vi.fn();
    const { unmount } = render(<TacticalsList marcas={MARCAS} onVerLinea={onVerLinea} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Ver las líneas de Tacticals BPS Noviembre Q1FY27' }));
    await userEvent.click(screen.getByRole('button', { name: 'Ver ventas de la línea 3' }));

    expect(onVerLinea).toHaveBeenCalledWith(BPS.lineas[2]);
    unmount();
    render(<TacticalsList marcas={MARCAS} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Ver las líneas de Tacticals BPS Noviembre Q1FY27' }));
    expect(screen.queryByRole('button', { name: /Ver ventas/ })).not.toBeInTheDocument();
  });
});

describe('TacticalsList Cobranza (handoffs/tactical-cobranza-tarea.md S3, S4)', () => {
  const COBRADO = { ...REBATE, cobranza: COBRANZA_FONDO };

  beforeEach(() => {
    tacticalsAPI.listar.mockResolvedValue({ data: { ...pagina([BPS, COBRADO], 2), kpis: KPIS_COBRANZA } });
    tacticalsAPI.cobrar.mockResolvedValue({ data: COBRADO });
  });

  it('shows Pendientes de cobro and Cobrados with their count, generated of cap per currency and how many have no cap', async () => {
    render(<TacticalsList marcas={MARCAS} />);

    const kpis = await screen.findByRole('region', { name: 'Cobranza de los tacticals' });
    // Tacticals approval S16: "Pendientes" alone read like the approval count beside it.
    expect(within(kpis).queryByText('Pendientes')).not.toBeInTheDocument();
    expect(within(kpis).getByText('Pendientes de cobro').closest('div')).toHaveTextContent(
      'Pendientes de cobro12 tacticalsARS 4.380.250 de 6.000.000 · USD 1.920 · tope 800 (líneas con tope)3 sin tope',
    );
    expect(within(kpis).getByText('Cobrados').closest('div')).toHaveTextContent(
      /^Cobrados7 tacticalsARS 2\.115\.000 de 2\.500\.000 · USD 640 de 800$/,
    );
    expect(kpis).toHaveTextContent('Monto: lo que generaron las líneas de cada tactical de su tope, por moneda.');
  });

  it('a currency-less group reads a dash, and a single tactical reads singular', async () => {
    const kpis = { pendientes: { cantidad: 1, montos: [] }, cobrados: { cantidad: 0, montos: [] } };
    tacticalsAPI.listar.mockResolvedValue({ data: { ...pagina([BPS], 1), kpis } });
    render(<TacticalsList marcas={MARCAS} />);

    const region = await screen.findByRole('region', { name: 'Cobranza de los tacticals' });
    expect(within(region).getByText('Pendientes de cobro').closest('div')).toHaveTextContent('Pendientes de cobro1 tactical—');
  });

  it('filters Pendientes / Cobrados / Todos, and Limpiar filtros goes back to Todos', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');
    const cobranza = screen.getByRole('group', { name: 'Cobranza' });

    await userEvent.click(within(cobranza).getByRole('button', { name: 'Cobrados' }));
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ cobranza: 'cobrados' }));
    await userEvent.click(within(cobranza).getByRole('button', { name: 'Pendientes de cobro' }));
    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ cobranza: 'pendientes' }));
    await userEvent.click(screen.getByRole('button', { name: 'Limpiar filtros' }));
    await waitFor(() => expect(ultimaConsulta()).toEqual({ estado: 'vigentes', page: 1, page_size: 50 }));
    expect(within(cobranza).getByRole('button', { name: 'Todos' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('each row says Pendiente or Cobrado with its date', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');

    expect(within(filaDe('Tacticals BPS')).getByText('Pendiente')).toBeInTheDocument();
    expect(within(filaDe('Rebate HP Q1FY27')).getByText('Cobrado 09/11/2026')).toBeInTheDocument();
  });

  it('opens the box under the row, saves and asks the list again; without the permission there is no button', async () => {
    render(<TacticalsList marcas={MARCAS} puedeGestionar={(tipo) => tipo === 'sell_out'} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');
    expect(within(filaDe('Rebate HP Q1FY27')).queryByRole('button', { name: /cobro/ })).not.toBeInTheDocument();
    const pedidos = tacticalsAPI.listar.mock.calls.length;

    await userEvent.click(screen.getByRole('button', { name: 'Cargar cobro de Tacticals BPS Noviembre Q1FY27' }));
    const caja = screen.getByRole('form', { name: 'Cobranza de Tacticals BPS Noviembre Q1FY27' });
    await userEvent.type(within(caja).getByLabelText('Fecha de cobro *'), '2026-11-09');
    await userEvent.click(within(caja).getByRole('button', { name: 'Guardar' }));

    expect(tacticalsAPI.cobrar).toHaveBeenCalledWith(1, expect.objectContaining({ fecha_cobro: '2026-11-09' }));
    await waitFor(() => expect(tacticalsAPI.listar.mock.calls.length).toBeGreaterThan(pedidos));
    expect(screen.queryByRole('form', { name: /Cobranza de/ })).not.toBeInTheDocument();
  });

  // Tacticals approval S16: "a tactical pending approval must not offer 'Cargar cobro' (disabled with tooltip 'Se aprueba
  // antes de cobrar')".
  it('a tactical waiting for approval shows Cargar cobro disabled with the tooltip, and it opens nothing', async () => {
    const pendiente = { ...BPS, estado: 'pendiente', cobranza: null };
    tacticalsAPI.listar.mockResolvedValue({ data: { ...pagina([pendiente, COBRADO], 2), kpis: KPIS_COBRANZA } });
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');

    const boton = screen.getByRole('button', { name: 'Cargar cobro de Tacticals BPS Noviembre Q1FY27' });
    expect(boton).toHaveAttribute('aria-disabled', 'true');
    expect(boton).toHaveAttribute('title', 'Se aprueba antes de cobrar');
    expect(boton).toHaveAccessibleDescription('Se aprueba antes de cobrar');
    await userEvent.click(boton);
    expect(screen.queryByRole('form', { name: /Cobranza de/ })).not.toBeInTheDocument();
    expect(boton).toHaveAttribute('aria-expanded', 'false');
    // An approved row keeps its working button.
    expect(screen.getByRole('button', { name: 'Editar cobro de Rebate HP Q1FY27' })).not.toHaveAttribute('aria-disabled');
  });

  it('a tactical back to pending that kept its record shows Editar cobro disabled too', async () => {
    const pendiente = { ...COBRADO, estado: 'pendiente' };
    tacticalsAPI.listar.mockResolvedValue({ data: { ...pagina([pendiente], 1), kpis: KPIS_COBRANZA } });
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} />);

    const boton = await screen.findByRole('button', { name: 'Editar cobro de Rebate HP Q1FY27' });
    expect(boton).toHaveAttribute('aria-disabled', 'true');
    expect(boton).toHaveAttribute('title', 'Se aprueba antes de cobrar');
  });

  it('a collected row offers Editar cobro, and the box toggles closed', async () => {
    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');

    const boton = screen.getByRole('button', { name: 'Editar cobro de Rebate HP Q1FY27' });
    expect(boton).toHaveClass('btn-tesla', 'outline-subtle-success', 'sm');
    expect(screen.getByRole('button', { name: 'Cargar cobro de Tacticals BPS Noviembre Q1FY27' })).toHaveClass(
      'btn-tesla',
      'outline-subtle-success',
      'sm',
    );
    await userEvent.click(boton);
    expect(boton).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByLabelText('Distribuidor')).toHaveValue('Grupo Núcleo');
    await userEvent.click(boton);
    expect(screen.queryByRole('form', { name: /Cobranza de/ })).not.toBeInTheDocument();
  });
});

describe('TacticalsList approval (handoffs/tacticals-aprobacion-plan.md S8)', () => {
  const PENDIENTE = { ...BPS, estado: 'pendiente', lineas: BPS.lineas.map((l) => ({ ...l, estado: 'pendiente' })) };
  const APROBADO = { ...REBATE, aprobado_por: 9, aprobado_por_nombre: 'Alejandro', aprobado_at: '2026-11-10T15:00:00Z' };

  it('filters the tacticals pending approval', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');

    await userEvent.click(screen.getByRole('button', { name: 'Pendientes de aprobación' }));

    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ estado: 'pendientes_aprobacion' }));
  });

  it('a pending tactical reads so, and an approved one says who approved it and when', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([PENDIENTE, APROBADO]) });
    render(<TacticalsList marcas={MARCAS} />);

    await screen.findByText('Tacticals BPS Noviembre Q1FY27');
    expect(within(filaDe('Tacticals BPS Noviembre Q1FY27')).getByText('Pendiente de aprobación')).toBeInTheDocument();
    expect(within(filaDe('Rebate HP Q1FY27')).getByText('Aprobado por Alejandro el 10/11/2026')).toBeInTheDocument();
  });

  it('offers Aprobar only with the permission and only on a pending tactical', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([PENDIENTE, APROBADO]) });
    const { unmount } = render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));
    expect(screen.queryByRole('menuitem', { name: 'Aprobar' })).not.toBeInTheDocument();
    unmount();

    render(<TacticalsList marcas={MARCAS} puedeGestionar={() => true} puedeAprobar />);
    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));
    expect(screen.getByRole('menuitem', { name: 'Aprobar' })).toBeInTheDocument();
    await userEvent.keyboard('{Escape}');
    await userEvent.click(screen.getByRole('button', { name: 'Acciones de Rebate HP Q1FY27' }));
    expect(screen.queryByRole('menuitem', { name: 'Aprobar' })).not.toBeInTheDocument();
  });

  it('an approver who does not manage the kind still gets Aprobar', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([PENDIENTE]) });
    render(<TacticalsList marcas={MARCAS} puedeAprobar />);

    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));

    expect(screen.getByRole('menuitem', { name: 'Aprobar' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: 'Anular' })).not.toBeInTheDocument();
  });

  it('asks for confirmation, approves and asks the list again', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([PENDIENTE]) });
    tacticalsAPI.aprobar.mockResolvedValue({ data: { ...PENDIENTE, estado: 'activo' } });
    const onCambio = vi.fn();
    render(<TacticalsList marcas={MARCAS} puedeAprobar onCambio={onCambio} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Aprobar' }));

    const dialogo = screen.getByRole('dialog', { name: '¿Aprobar Tacticals BPS Noviembre Q1FY27?' });
    expect(dialogo).toHaveTextContent('Sus 3 líneas empiezan a aplicar');
    expect(tacticalsAPI.aprobar).not.toHaveBeenCalled();
    const pedidas = tacticalsAPI.listar.mock.calls.length;
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Aprobar tactical' }));

    expect(tacticalsAPI.aprobar).toHaveBeenCalledWith(1);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(tacticalsAPI.listar.mock.calls.length).toBeGreaterThan(pedidas);
    expect(onCambio).toHaveBeenCalled();
  });

  it("shows the server's refusal inside the dialog; Cancelar approves nothing", async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([PENDIENTE]) });
    tacticalsAPI.aprobar.mockRejectedValue({ response: { status: 409, data: { error: { message: 'El tactical 1 ya está aprobado' } } } });
    render(<TacticalsList marcas={MARCAS} puedeAprobar />);
    await userEvent.click(await screen.findByRole('button', { name: 'Acciones de Tacticals BPS Noviembre Q1FY27' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Aprobar' }));
    const dialogo = screen.getByRole('dialog');
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Aprobar tactical' }));

    expect(await within(dialogo).findByRole('alert')).toHaveTextContent('El tactical 1 ya está aprobado');
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('TacticalsList approval inbox (handoffs/tacticals-aprobacion-plan.md S11, S12)', () => {
  const PENDIENTE = { ...BPS, estado: 'pendiente', lineas: BPS.lineas.map((l) => ({ ...l, estado: 'pendiente' })) };
  const sueltas = () => screen.getByRole('region', { name: 'Cargas sueltas pendientes de aprobación' });

  beforeEach(() => {
    tacticalsAPI.listar.mockResolvedValue({ data: { ...pagina([PENDIENTE]), kpis: KPIS_COBRANZA, pendientes_aprobacion: 4 } });
    tacticalsAPI.cargasPendientes.mockResolvedValue({ data: { items: CARGAS_PENDIENTES } });
  });

  it('under the pending filter lists the standalone loads, and Aprobar opens the record where it is approved', async () => {
    const onVerLinea = vi.fn();
    render(<TacticalsList marcas={MARCAS} puedeAprobar onVerLinea={onVerLinea} />);
    await screen.findByText('Tacticals BPS Noviembre Q1FY27');
    expect(tacticalsAPI.cargasPendientes).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole('button', { name: 'Pendientes de aprobación' }));

    await waitFor(() => expect(tacticalsAPI.cargasPendientes).toHaveBeenCalledWith({ page: 1, page_size: 50 }));
    const region = await screen.findByRole('region', { name: 'Cargas sueltas pendientes de aprobación' });
    const bono = within(region).getByRole('row', { name: /Bono TP-Link/ });
    expect(bono).toHaveTextContent('Bono sell in');
    expect(bono).toHaveTextContent('01/10 al 31/12/2026');
    expect(bono).toHaveTextContent('Martina');
    expect(within(region).getByRole('row', { name: /SP Epson noviembre/ })).toHaveTextContent('Campaña sell out');
    expect(within(region).getByRole('row', { name: /NC Lenovo octubre/ })).toHaveTextContent('Compra sell in');
    await userEvent.click(within(bono).getByRole('button', { name: 'Aprobar Bono TP-Link' }));
    expect(onVerLinea).toHaveBeenCalledWith(CARGAS_PENDIENTES[1]);
  });

  it('without the permission each load offers Ver instead', async () => {
    const onVerLinea = vi.fn();
    render(<TacticalsList marcas={MARCAS} onVerLinea={onVerLinea} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));

    await screen.findByRole('region', { name: 'Cargas sueltas pendientes de aprobación' });
    expect(within(sueltas()).queryByRole('button', { name: /^Aprobar/ })).not.toBeInTheDocument();
    await userEvent.click(within(sueltas()).getByRole('button', { name: 'Ver SP Epson noviembre' }));
    expect(onVerLinea).toHaveBeenCalledWith(CARGAS_PENDIENTES[0]);
  });

  it('a pending offset has no record to open: Aprobar asks here, approves it and asks the inbox again (S10)', async () => {
    const onVerLinea = vi.fn();
    const onCambio = vi.fn();
    tacticalsAPI.aprobarOffset.mockResolvedValue({ data: { ...CARGA_OFFSET, estado: 'activa' } });
    render(<TacticalsList marcas={MARCAS} puedeAprobar onVerLinea={onVerLinea} onCambio={onCambio} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));
    const offset = await within(await screen.findByRole('region', { name: 'Cargas sueltas pendientes de aprobación' })).findByRole('row', {
      name: /Offset Epson/,
    });
    expect(offset).toHaveTextContent('Offset de ganancia');
    expect(offset).toHaveTextContent('Desde 01/11/2026');

    await userEvent.click(within(offset).getByRole('button', { name: 'Aprobar Offset Epson' }));
    const dialogo = screen.getByRole('dialog', { name: '¿Aprobar Offset Epson?' });
    expect(dialogo).toHaveTextContent('Empieza a aplicar en la rentabilidad desde ahora');
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Aprobar offset' }));

    expect(tacticalsAPI.aprobarOffset).toHaveBeenCalledWith(905);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(tacticalsAPI.cargasPendientes).toHaveBeenCalledTimes(2);
    expect(onCambio).toHaveBeenCalled();
    expect(onVerLinea).not.toHaveBeenCalled();
  });

  it('a refused offset approval says why inside the dialog, and Cancelar closes it', async () => {
    tacticalsAPI.aprobarOffset.mockRejectedValue({ response: { data: { detail: 'El offset 905 ya está aprobado' } } });
    render(<TacticalsList marcas={MARCAS} puedeAprobar />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Aprobar Offset Epson' }));

    await userEvent.click(screen.getByRole('button', { name: 'Aprobar offset' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('El offset 905 ya está aprobado');
    await userEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('without the permission a pending offset is listed with nothing to open', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));

    const offset = await within(await screen.findByRole('region', { name: 'Cargas sueltas pendientes de aprobación' })).findByRole('row', {
      name: /Offset Epson/,
    });
    expect(within(offset).queryByRole('button')).not.toBeInTheDocument();
  });

  it('past one page the rest of the pending loads is on the next pages (S11, verifier A2)', async () => {
    const muchas = Array.from({ length: 50 }, (_, i) => ({ ...CARGA_OFFSET, id: 1000 - i, nombre: `Offset ${1000 - i}` }));
    tacticalsAPI.cargasPendientes.mockImplementation(async ({ page }) => ({
      data: page === 1 ? { items: muchas, total: 51, page: 1, page_size: 50 } : { items: [CARGA_OFFSET], total: 51, page: 2, page_size: 50 },
    }));
    render(<TacticalsList marcas={MARCAS} puedeAprobar />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));
    const region = await screen.findByRole('region', { name: 'Cargas sueltas pendientes de aprobación' });
    expect(await within(region).findByText('mostrando 1-50 de 51 cargas')).toBeInTheDocument();

    await userEvent.click(within(region).getByRole('button', { name: 'Página 2' }));

    await waitFor(() => expect(tacticalsAPI.cargasPendientes).toHaveBeenLastCalledWith({ page: 2, page_size: 50 }));
    expect(await within(sueltas()).findByRole('row', { name: /Offset Epson/ })).toBeInTheDocument();
    expect(within(sueltas()).getByText('mostrando 51-51 de 51 cargas')).toBeInTheDocument();
  });

  it('approving the only load of the last page goes back a page: the rest stays reachable (S11, verifier A2)', async () => {
    const muchas = Array.from({ length: 50 }, (_, i) => ({ ...CARGA_OFFSET, id: 1000 - i, nombre: `Offset ${1000 - i}` }));
    let aprobado = false;
    tacticalsAPI.aprobarOffset.mockImplementation(async () => {
      aprobado = true;
      return { data: { ...CARGA_OFFSET, estado: 'activa' } };
    });
    tacticalsAPI.cargasPendientes.mockImplementation(async ({ page }) => {
      if (aprobado) return { data: page === 1 ? { items: muchas, total: 50, page: 1, page_size: 50 } : { items: [], total: 50, page, page_size: 50 } };
      return { data: page === 1 ? { items: muchas, total: 51, page: 1, page_size: 50 } : { items: [CARGA_OFFSET], total: 51, page: 2, page_size: 50 } };
    });
    render(<TacticalsList marcas={MARCAS} puedeAprobar />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));
    const region = await screen.findByRole('region', { name: 'Cargas sueltas pendientes de aprobación' });
    await userEvent.click(await within(region).findByRole('button', { name: 'Página 2' }));
    await userEvent.click(await within(sueltas()).findByRole('button', { name: 'Aprobar Offset Epson' }));
    await userEvent.click(screen.getByRole('button', { name: 'Aprobar offset' }));

    await waitFor(() => expect(tacticalsAPI.cargasPendientes).toHaveBeenLastCalledWith({ page: 1, page_size: 50 }));
    expect(await within(sueltas()).findByRole('row', { name: /Offset 1000/ })).toBeInTheDocument();
  });

  it('one page of pending loads shows no pager', async () => {
    tacticalsAPI.cargasPendientes.mockResolvedValue({ data: { items: CARGAS_PENDIENTES, total: 4, page: 1, page_size: 50 } });
    render(<TacticalsList marcas={MARCAS} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));
    const region = await screen.findByRole('region', { name: 'Cargas sueltas pendientes de aprobación' });
    await within(region).findByRole('row', { name: /Offset Epson/ });
    expect(within(region).queryByText(/^mostrando/)).not.toBeInTheDocument();
  });

  it('asks only the kind of the Tipo filter, again on a reload, and shows nothing when none waits', async () => {
    const { rerender } = render(<TacticalsList marcas={MARCAS} tipoInicial="sell_in" />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));
    await waitFor(() => expect(tacticalsAPI.cargasPendientes).toHaveBeenCalledWith({ tipo: 'sell_in', page: 1, page_size: 50 }));

    tacticalsAPI.cargasPendientes.mockResolvedValue({ data: { items: [] } });
    rerender(<TacticalsList marcas={MARCAS} tipoInicial="sell_in" version={1} />);

    await waitFor(() => expect(tacticalsAPI.cargasPendientes).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Cargas sueltas pendientes de aprobación' })).not.toBeInTheDocument());
  });

  it('says when the standalone loads could not be loaded', async () => {
    tacticalsAPI.cargasPendientes.mockRejectedValue(new Error('500'));
    render(<TacticalsList marcas={MARCAS} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Pendientes de aprobación' }));

    expect(await screen.findByText('No se pudieron cargar las cargas sueltas pendientes.')).toBeInTheDocument();
  });

  it('counts what waits for approval apart from the money KPIs, and the count selects the pending filter', async () => {
    render(<TacticalsList marcas={MARCAS} />);
    const kpis = await screen.findByRole('region', { name: 'Cobranza de los tacticals' });

    expect(within(kpis).getByText('Pendientes de cobro').closest('div')).toHaveTextContent(/^Pendientes de cobro12 tacticals/);
    expect(kpis).toHaveTextContent('Sin los pendientes de aprobación.');
    await userEvent.click(within(kpis).getByRole('button', { name: '4 pendientes de aprobación' }));

    await waitFor(() => expect(ultimaConsulta()).toMatchObject({ estado: 'pendientes_aprobacion' }));
    expect(screen.getByRole('group', { name: 'Estado' }).querySelector('[aria-pressed="true"]')).toHaveTextContent(
      'Pendientes de aprobación',
    );
  });

  it('one pending load reads singular, and a list answer without the count shows none', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: { ...pagina([PENDIENTE]), kpis: KPIS_COBRANZA, pendientes_aprobacion: 1 } });
    const { unmount } = render(<TacticalsList marcas={MARCAS} />);
    expect(await screen.findByRole('button', { name: '1 pendiente de aprobación' })).toBeInTheDocument();
    unmount();

    tacticalsAPI.listar.mockResolvedValue({ data: { ...pagina([PENDIENTE]), kpis: KPIS_COBRANZA } });
    render(<TacticalsList marcas={MARCAS} />);
    await screen.findByRole('region', { name: 'Cobranza de los tacticals' });
    expect(screen.queryByRole('button', { name: /^\d+ pendientes? de aprobación$/ })).not.toBeInTheDocument();
  });
});

// siso-pago-verificado S3 (owner 16/12: "ese que verificó se pinte la celda de un color para saber que está ok"): a
// verified payment's cell is green with "Verificado por X el dd/mm hh:mm"; only `tacticals.verificar_pagos` sees the check.
describe('TacticalsList pago verificado (siso-pago-verificado S3)', () => {
  const VERIFICADA = {
    ...COBRANZA_FONDO,
    verificado: true,
    verificado_por: 2,
    verificado_por_nombre: 'Alejandro',
    verificado_at: '2026-11-10T15:05:00Z',
  };
  const VERIFICADO = { ...REBATE, cobranza: VERIFICADA };
  const SIN_VERIFICAR = { ...REBATE, cobranza: { ...COBRANZA_FONDO, verificado: false } };
  const celdaDeCobro = (nombre) => within(filaDe(nombre)).getByText(/^Cobrado /).closest('td');

  it('paints a verified payment green with who and when, also for a user who cannot check it', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([BPS, VERIFICADO], 2) });
    render(<TacticalsList marcas={MARCAS} />);
    await screen.findByText('Rebate HP Q1FY27');

    const celda = celdaDeCobro('Rebate HP Q1FY27');
    expect(celda.className).toMatch(/verificado/);
    expect(celda).toHaveAttribute('title', 'Verificado por Alejandro el 10/11 12:05');
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  });

  it('an unverified payment is not green and has no tooltip', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([SIN_VERIFICAR], 1) });
    render(<TacticalsList marcas={MARCAS} puedeVerificar />);
    await screen.findByText('Rebate HP Q1FY27');

    const celda = celdaDeCobro('Rebate HP Q1FY27');
    expect(celda.className).not.toMatch(/verificado/);
    expect(celda).not.toHaveAttribute('title');
    expect(within(celda).getByRole('checkbox', { name: 'Pago verificado de Rebate HP Q1FY27' })).not.toBeChecked();
  });

  it('with the permission, checking a payment saves it and reloads the list; a tactical without a payment has no check', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([BPS, SIN_VERIFICAR], 2) });
    tacticalsAPI.verificarCobro.mockResolvedValue({ data: VERIFICADO });
    render(<TacticalsList marcas={MARCAS} puedeVerificar />);
    await screen.findByText('Rebate HP Q1FY27');
    expect(within(filaDe('Tacticals BPS Noviembre Q1FY27')).queryByRole('checkbox')).not.toBeInTheDocument();
    const consultas = tacticalsAPI.listar.mock.calls.length;

    await userEvent.click(screen.getByRole('checkbox', { name: 'Pago verificado de Rebate HP Q1FY27' }));

    expect(tacticalsAPI.verificarCobro).toHaveBeenCalledWith(REBATE.id, true);
    await waitFor(() => expect(tacticalsAPI.listar.mock.calls.length).toBeGreaterThan(consultas));
  });

  it('unchecking sends false, and a failure says so and keeps the payment as it was', async () => {
    tacticalsAPI.listar.mockResolvedValue({ data: pagina([VERIFICADO], 1) });
    tacticalsAPI.verificarCobro.mockRejectedValue({ response: { data: { detail: 'Falta el permiso tacticals.verificar_pagos' } } });
    render(<TacticalsList marcas={MARCAS} puedeVerificar />);
    await screen.findByText('Rebate HP Q1FY27');

    const check = screen.getByRole('checkbox', { name: 'Pago verificado de Rebate HP Q1FY27' });
    expect(check).toBeChecked();
    await userEvent.click(check);

    expect(tacticalsAPI.verificarCobro).toHaveBeenCalledWith(REBATE.id, false);
    expect(await screen.findByRole('alert')).toHaveTextContent('Falta el permiso tacticals.verificar_pagos');
    expect(celdaDeCobro('Rebate HP Q1FY27').className).toMatch(/verificado/);

    // The error belongs to that attempt: changing a filter clears it.
    await userEvent.click(within(screen.getByRole('group', { name: 'Cobranza' })).getByRole('button', { name: 'Cobrados' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });
});
