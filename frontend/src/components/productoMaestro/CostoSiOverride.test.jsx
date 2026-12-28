/**
 * Costo SI override from the product ficha (costo-si-override T3, S1-S4): the GBP cost stays read-only, the costo SI
 * shows the override in force, and with `puede_editar` "Pisar costo SI" loads a new one (value, date, the
 * "Se actualiza solo" tick, sell in / sell out exclusions by load mode and by line or campaign, motivo). The history
 * lists every override and "Quitar" removes one with a motivo.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FichaProducto from './FichaProducto';
import {
  costoSiOverrideAPI,
  productoMaestroAPI,
  productoTnVinculosAPI,
  productoMarcasAPI,
  productoCategoriasAPI,
} from '../../services/api';

vi.mock('../../services/api', () => ({
  default: { get: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
  productoMaestroAPI: { leer: vi.fn(), guardar: vi.fn() },
  productoSpecsAPI: { leer: vi.fn(), guardar: vi.fn(), precargar: vi.fn(), valores: vi.fn(), campos: vi.fn() },
  productoImagenesAPI: { leer: vi.fn(), subirFoto: vi.fn(), subirLogo: vi.fn(), volverAlLogoDeFabrica: vi.fn(), marcarPantalla: vi.fn(), foto: vi.fn(), imagen: vi.fn(), zip: vi.fn() },
  productoTnVinculosAPI: { leer: vi.fn(), candidatos: vi.fn(), vincular: vi.fn() },
  productoMarcasAPI: { listar: vi.fn() },
  productoCategoriasAPI: { listar: vi.fn() },
  costoSiOverrideAPI: { leer: vi.fn(), crear: vi.fn(), anular: vi.fn() },
  registerAuthFailureHandler: vi.fn(),
}));

const campo = (valor) => ({ valor, gbp: valor, overrideado: false });

const maestro = () => ({
  item_id: 455,
  codigo: '4897098683446',
  tipo_specs: null,
  campos: {
    nombre: campo('Adaptador Bluetooth UB500'),
    marca_id: { ...campo(12), nombre: 'TP-LINK', gbp_nombre: 'TP-LINK' },
    categoria_id: { ...campo(61), nombre: 'CONECTIVIDAD', gbp_nombre: 'CONECTIVIDAD' },
    subcategoria_id: { ...campo(3855), nombre: 'ANTENAS WIFI', gbp_nombre: 'ANTENAS WIFI' },
  },
  unidades_caja: null,
  textos: {},
  mla_ganadora: null,
  lectura: {
    costo: 4.6606,
    moneda_costo: 'USD',
    costo_si: 3.8,
    costo_si_moneda: 'USD',
    costo_si_fuente: 'costo_si',
    iva: 10.5,
    stock: 964,
    precio_lista_ml: 11999,
    proveedor: 'PC-ARTS ARGENTINA S.A.',
    publicaciones_ml: 3,
  },
  can_edit: false,
  can_edit_unidades: false,
});

const OPCIONES = {
  sell_in_alcances: [
    { valor: 'productos', label: 'Productos' },
    { valor: 'marca', label: 'Marca' },
    { valor: 'categoria', label: 'Categoría' },
    { valor: 'factura', label: 'Factura' },
  ],
  sell_in_lineas: [
    { tipo: 'bono', id: 11, label: 'Loyalty TP-LINK', alcance: 'marca' },
    { tipo: 'compra', id: 21, label: 'Factura A-0001-00000123', alcance: 'factura' },
  ],
  sell_out_tipos: [
    { valor: 'por_unidad', label: 'Por unidad' },
    { valor: 'porcentaje', label: 'Porcentaje' },
    { valor: 'monto_total', label: 'Monto total' },
  ],
  sell_out_campanas: [
    { id: 31, label: 'Hot Sale TP-LINK', tipo: 'porcentaje', fecha_desde: '2026-11-01', fecha_hasta: '2026-11-30' },
    { id: 32, label: 'Black Friday', tipo: 'monto_total', fecha_desde: '2026-11-20', fecha_hasta: '2026-11-30' },
  ],
};

const override = (over = {}) => ({
  id: 7,
  fecha_desde: '2026-11-01',
  costo: 3.5,
  moneda: 'USD',
  se_actualiza: false,
  sell_in_alcances_excluidos: [],
  sell_in_bonos_excluidos: [],
  sell_in_compras_excluidas: [],
  sell_out_tipos_excluidos: ['porcentaje'],
  sell_out_campanas_excluidas: [32],
  motivo: 'Acuerdo especial con la marca',
  costo_si_anterior: 3.8,
  usuario: { id: 1, nombre: 'Gabe' },
  created_at: '2026-11-29T15:00:00Z',
  anulado: null,
  ...over,
});

const datos = (over = {}) => ({
  item_id: 455,
  moneda: 'USD',
  inicio: '2026-10-01',
  costo_si_actual: 3.8,
  puede_editar: true,
  vigente_id: 7,
  overrides: [
    override(),
    override({
      id: 5,
      fecha_desde: '2026-10-15',
      costo: 4,
      se_actualiza: true,
      sell_out_tipos_excluidos: [],
      sell_out_campanas_excluidas: [],
      motivo: 'Primera prueba',
      anulado: { por: { id: 2, nombre: 'Ana' }, at: '2026-10-20T12:00:00Z', motivo: 'Cargado mal' },
    }),
  ],
  opciones: OPCIONES,
  ...over,
});

const hoy = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const VACIO = {
  sell_in_alcances_excluidos: [],
  sell_in_bonos_excluidos: [],
  sell_in_compras_excluidas: [],
  sell_out_tipos_excluidos: [],
  sell_out_campanas_excluidas: [],
};

beforeEach(() => {
  vi.clearAllMocks();
  productoMaestroAPI.leer.mockResolvedValue({ data: maestro() });
  productoTnVinculosAPI.leer.mockResolvedValue({ data: { item_id: 455, origen: null, tn: null, can_edit: false } });
  productoMarcasAPI.listar.mockResolvedValue({ data: [] });
  productoCategoriasAPI.listar.mockResolvedValue({ data: [] });
  costoSiOverrideAPI.leer.mockResolvedValue({ data: datos() });
  costoSiOverrideAPI.crear.mockResolvedValue({ data: override({ id: 9 }) });
  costoSiOverrideAPI.anular.mockResolvedValue({ data: {} });
});

/** Opens "Pisar costo SI" and returns the panel. */
async function abrir(user) {
  await user.click(await screen.findByRole('button', { name: 'Pisar costo SI' }));
  return screen.getByRole('form', { name: 'Pisar costo SI' });
}

async function completar(user, panel, { valor = '4,25', motivo = 'Precio acordado' } = {}) {
  await user.type(within(panel).getByLabelText('Valor'), valor);
  if (motivo) await user.type(within(panel).getByLabelText('Motivo'), motivo);
}

describe('Costo SI override: reading', () => {
  it('keeps the GBP cost read-only and shows the costo SI with the override in force', async () => {
    render(<FichaProducto itemId={455} />);

    expect(await screen.findByText('Override desde 01/11 · fijo · Gabe')).toBeInTheDocument();
    expect(screen.getByText('USD 4,66')).toBeInTheDocument();
    expect(screen.getByText('USD 3,80')).toBeInTheDocument();
    expect(costoSiOverrideAPI.leer).toHaveBeenCalledWith(455);
    // The GBP cost is never an input.
    expect(screen.queryByRole('textbox', { name: 'Costo' })).not.toBeInTheDocument();
  });

  it('lists the history, with what was excluded and the removed ones as removed', async () => {
    render(<FichaProducto itemId={455} />);

    const historial = await screen.findByRole('list', { name: 'Historial de overrides del costo SI' });
    const [vigente, quitado] = within(historial).getAllByRole('listitem');
    expect(within(vigente).getByText('Vigente')).toBeInTheDocument();
    expect(within(vigente).getByText(/Desde 01\/11\/2026/)).toBeInTheDocument();
    expect(within(vigente).getByText(/USD 3,50/)).toBeInTheDocument();
    expect(within(vigente).getByText(/Fijo/)).toBeInTheDocument();
    expect(within(vigente).getByText(/antes USD 3,80/)).toBeInTheDocument();
    expect(within(vigente).getByText(/Gabe/)).toBeInTheDocument();
    expect(within(vigente).getByText('Acuerdo especial con la marca')).toBeInTheDocument();
    expect(within(vigente).getByText('Sell out que no aplican: Porcentaje, Black Friday')).toBeInTheDocument();

    expect(within(quitado).getByText('Quitado')).toBeInTheDocument();
    expect(within(quitado).getByText(/Quitado por Ana el 20\/10\/2026.*Cargado mal/)).toBeInTheDocument();
    expect(within(quitado).queryByRole('button', { name: 'Quitar' })).not.toBeInTheDocument();
  });

  it('without puede_editar there is no "Pisar costo SI" and no "Quitar"', async () => {
    costoSiOverrideAPI.leer.mockResolvedValue({ data: datos({ puede_editar: false }) });
    render(<FichaProducto itemId={455} />);

    await screen.findByText('Override desde 01/11 · fijo · Gabe');
    expect(screen.queryByRole('button', { name: 'Pisar costo SI' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Quitar' })).not.toBeInTheDocument();
  });
});

describe('Costo SI override: loading one', () => {
  it('everything applies by default: all ticked, empty exclusion lists', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    expect(within(panel).getByLabelText('Se actualiza solo')).toBeChecked();
    for (const nombre of ['Productos', 'Marca', 'Categoría', 'Factura', 'Loyalty TP-LINK', 'Factura A-0001-00000123']) {
      expect(within(panel).getByRole('checkbox', { name: nombre })).toBeChecked();
    }
    for (const nombre of ['Por unidad', 'Porcentaje', 'Monto total', /Hot Sale TP-LINK/, /Black Friday/]) {
      expect(within(panel).getByRole('checkbox', { name: nombre })).toBeChecked();
    }
    expect(within(panel).getByLabelText('Desde')).toHaveAttribute('min', '2026-10-01');
    expect(within(panel).getByLabelText('Desde')).toHaveAttribute('max', hoy());
    expect(within(panel).getByText('USD')).toBeInTheDocument();

    await completar(user, panel);
    await user.click(within(panel).getByRole('button', { name: 'Guardar' }));

    expect(costoSiOverrideAPI.crear).toHaveBeenCalledWith(455, {
      fecha_desde: hoy(),
      costo: 4.25,
      se_actualiza: true,
      ...VACIO,
      motivo: 'Precio acordado',
    });
  });

  it('unticking a mode, a line, a tipo and a campaign sends each in its exclusion list', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    await user.click(within(panel).getByRole('checkbox', { name: 'Categoría' }));
    await user.click(within(panel).getByRole('checkbox', { name: 'Loyalty TP-LINK' }));
    await user.click(within(panel).getByRole('checkbox', { name: 'Factura A-0001-00000123' }));
    await user.click(within(panel).getByRole('checkbox', { name: 'Porcentaje' }));
    await user.click(within(panel).getByRole('checkbox', { name: /Black Friday/ }));
    await completar(user, panel);
    await user.clear(within(panel).getByLabelText('Desde'));
    await user.type(within(panel).getByLabelText('Desde'), '2026-11-05');
    await user.click(within(panel).getByRole('button', { name: 'Guardar' }));

    expect(costoSiOverrideAPI.crear).toHaveBeenCalledWith(455, {
      fecha_desde: '2026-11-05',
      costo: 4.25,
      se_actualiza: true,
      sell_in_alcances_excluidos: ['categoria'],
      sell_in_bonos_excluidos: [11],
      sell_in_compras_excluidas: [21],
      sell_out_tipos_excluidos: ['porcentaje'],
      sell_out_campanas_excluidas: [32],
      motivo: 'Precio acordado',
    });
  });

  it('a line or campaign of an unticked mode or tipo is disabled', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    await user.click(within(panel).getByRole('checkbox', { name: 'Marca' }));
    await user.click(within(panel).getByRole('checkbox', { name: 'Porcentaje' }));

    expect(within(panel).getByRole('checkbox', { name: 'Loyalty TP-LINK' })).toBeDisabled();
    expect(within(panel).getByRole('checkbox', { name: /Hot Sale TP-LINK/ })).toBeDisabled();
    expect(within(panel).getByRole('checkbox', { name: /Black Friday/ })).toBeEnabled();
  });

  it('fijo disables the sell in and sends empty sell in lists, keeping the sell out exclusions', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    await user.click(within(panel).getByRole('checkbox', { name: 'Marca' }));
    await user.click(within(panel).getByRole('checkbox', { name: 'Factura A-0001-00000123' }));
    await user.click(within(panel).getByRole('checkbox', { name: /Black Friday/ }));
    await user.click(within(panel).getByLabelText('Se actualiza solo'));

    expect(within(panel).getByText(/Fijo hasta la próxima modificación/)).toBeInTheDocument();
    expect(within(panel).getByRole('checkbox', { name: 'Productos' })).toBeDisabled();
    expect(within(panel).getByRole('checkbox', { name: 'Factura A-0001-00000123' })).toBeDisabled();
    expect(within(panel).getByRole('checkbox', { name: 'Por unidad' })).toBeEnabled();

    await completar(user, panel);
    await user.click(within(panel).getByRole('button', { name: 'Guardar' }));

    expect(costoSiOverrideAPI.crear).toHaveBeenCalledWith(455, {
      fecha_desde: hoy(),
      costo: 4.25,
      se_actualiza: false,
      ...VACIO,
      sell_out_campanas_excluidas: [32],
      motivo: 'Precio acordado',
    });
  });

  it('the motivo is required', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    await completar(user, panel, { motivo: '' });
    await user.type(within(panel).getByLabelText('Motivo'), '   ');
    await user.click(within(panel).getByRole('button', { name: 'Guardar' }));

    expect(within(panel).getByRole('alert')).toHaveTextContent('Escribí el motivo del override');
    expect(costoSiOverrideAPI.crear).not.toHaveBeenCalled();
  });

  it.each(['0', '0,00', ''])('a cost of "%s" is blocked: never zero or negative', async (valor) => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    if (valor) await user.type(within(panel).getByLabelText('Valor'), valor);
    await user.type(within(panel).getByLabelText('Motivo'), 'Precio acordado');
    await user.click(within(panel).getByRole('button', { name: 'Guardar' }));

    expect(within(panel).getByRole('alert')).toHaveTextContent('El valor tiene que ser mayor a cero');
    expect(costoSiOverrideAPI.crear).not.toHaveBeenCalled();
  });

  it('a minus sign cannot be typed in the value', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    await user.type(within(panel).getByLabelText('Valor'), '-5');
    expect(within(panel).getByLabelText('Valor')).toHaveValue('5');
  });

  it('shows the 422 message of the server', async () => {
    const user = userEvent.setup();
    costoSiOverrideAPI.crear.mockRejectedValue({
      response: { status: 422, data: { detail: 'La fecha no puede ser anterior al arranque del costo SI del producto (01/10/2026)' } },
    });
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    await completar(user, panel);
    await user.click(within(panel).getByRole('button', { name: 'Guardar' }));

    expect(await within(panel).findByRole('alert')).toHaveTextContent(
      'La fecha no puede ser anterior al arranque del costo SI del producto (01/10/2026)',
    );
  });

  it('after saving, reloads the override and the ficha and says the costo SI recalculates', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const panel = await abrir(user);

    await completar(user, panel);
    await user.click(within(panel).getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText(/El costo SI se recalcula en unos minutos/)).toBeInTheDocument();
    expect(screen.queryByRole('form', { name: 'Pisar costo SI' })).not.toBeInTheDocument();
    await waitFor(() => expect(costoSiOverrideAPI.leer).toHaveBeenCalledTimes(2));
    expect(productoMaestroAPI.leer).toHaveBeenCalledTimes(2);
  });
});

describe('Costo SI override: removing one', () => {
  it('"Quitar" asks for a motivo and sends it', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    await user.click(await screen.findByRole('button', { name: 'Quitar' }));
    await user.click(screen.getByRole('button', { name: 'Confirmar quitar' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Escribí por qué lo quitás');
    expect(costoSiOverrideAPI.anular).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText('Motivo para quitarlo'), 'Se cargó en el producto equivocado');
    await user.click(screen.getByRole('button', { name: 'Confirmar quitar' }));

    expect(costoSiOverrideAPI.anular).toHaveBeenCalledWith(455, 7, { motivo: 'Se cargó en el producto equivocado' });
    expect(await screen.findByText(/El costo SI se recalcula en unos minutos/)).toBeInTheDocument();
    await waitFor(() => expect(costoSiOverrideAPI.leer).toHaveBeenCalledTimes(2));
  });
});
