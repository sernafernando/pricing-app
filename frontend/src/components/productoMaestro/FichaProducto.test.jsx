/**
 * The product master's ficha (abm-productos T8, S9-S13): GBP fields with overrides and "Volver al valor de GBP",
 * units per box through Gestión Full's permission, the texts and their sources, the Tienda Nube link, and the specs
 * of notebooks and PCs with "No aplica". One "Guardar" sends only what changed.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FichaProducto from './FichaProducto';
import {
  nubimetricsAPI,
  productoImagenesAPI,
  productoMaestroAPI,
  productoSpecsAPI,
  productoTnVinculosAPI,
  productoMarcasAPI,
  productoCategoriasAPI,
} from '../../services/api';

vi.mock('../../services/api', () => ({
  default: { get: vi.fn(), interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } } },
  productoMaestroAPI: { leer: vi.fn(), guardar: vi.fn() },
  productoSpecsAPI: {
    leer: vi.fn(), guardar: vi.fn(), soltar: vi.fn(), precargar: vi.fn(), valores: vi.fn(), campos: vi.fn(),
    previaHerencia: vi.fn(() => Promise.resolve({ data: { codigo: 'x', variantes: [] } })), cambiarHerencia: vi.fn(), historialHerencia: vi.fn(() => Promise.resolve({ data: [] })), deshacerHerencia: vi.fn(),
  },
  productoImagenesAPI: { leer: vi.fn(), subirFoto: vi.fn(), subirLogo: vi.fn(), volverAlLogoDeFabrica: vi.fn(), marcarPantalla: vi.fn(), foto: vi.fn(), imagen: vi.fn(), zip: vi.fn() },
  productoTnVinculosAPI: { leer: vi.fn(), candidatos: vi.fn(), vincular: vi.fn() },
  productoMarcasAPI: { listar: vi.fn() },
  productoCategoriasAPI: { listar: vi.fn() },
  // The costo SI override block has its own tests (CostoSiOverride.test.jsx): here it reads nothing.
  costoSiOverrideAPI: { leer: vi.fn(() => Promise.reject(new Error('sin override'))), crear: vi.fn(), anular: vi.fn() },
  nubimetricsAPI: { mercado: vi.fn() },
  registerAuthFailureHandler: vi.fn(),
}));

const campo = (valor, gbp = valor, extra = {}) => ({ valor, gbp, overrideado: valor !== gbp, ...extra });

const maestro = (over = {}) => ({
  item_id: 455,
  codigo: '4897098683446',
  tipo_specs: null,
  campos: {
    nombre: campo('Adaptador Bluetooth 5.0 TP-Link UB500 Nano USB', 'BLUETOOTH TPLINK NANO USB UB500 BT 5.0'),
    ean: campo('4897098683446'),
    codigo_fabricante: campo('UB500'),
    marca_id: campo(12, 12, { nombre: 'TP-LINK', gbp_nombre: 'TP-LINK' }),
    categoria_id: campo(61, 61, { nombre: 'CONECTIVIDAD', gbp_nombre: 'CONECTIVIDAD' }),
    subcategoria_id: campo(3855, 3855, { nombre: 'ANTENAS WIFI', gbp_nombre: 'ANTENAS WIFI' }),
    garantia_dias: campo(180),
    peso_g: campo(35),
    ancho_cm: campo(14),
    largo_cm: campo(9),
    alto_cm: campo(3),
  },
  unidades_caja: null,
  textos: {
    titulo_ml: {
      fuente: 'ml',
      elegida: false,
      valor: 'Adaptador Bluetooth Tp-link Ub500',
      fuentes: { ml: 'Adaptador Bluetooth Tp-link Ub500', tn: null, gbp: 'Adaptador Bluetooth Ub400' },
    },
    titulo_web: { fuente: 'ml', elegida: false, valor: 'Adaptador Bluetooth Tp-link Ub500', fuentes: { tn: null, ml: 'Adaptador Bluetooth Tp-link Ub500', nombre: 'Adaptador Bluetooth 5.0 TP-Link UB500 Nano USB' } },
    descripcion_ml: { fuente: 'ml', elegida: false, valor: 'Bluetooth 5.0', fuentes: { ml: 'Bluetooth 5.0', tn: null, gbp: 'Viejo texto' } },
    descripcion_web: { fuente: 'ml', elegida: false, valor: 'Bluetooth 5.0', fuentes: { tn: null, ml: 'Bluetooth 5.0', gbp: 'Viejo texto' } },
  },
  mla_ganadora: 'MLA1442876593',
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
    tn_producto_id: null,
    tn_publicado: null,
  },
  can_edit: true,
  can_edit_unidades: true,
  ...over,
});

const specs = (over = {}) => ({
  item_id: 4874,
  tipo: 'notebook',
  campos: [
    { campo: 'cpu_marca', grupo: 'Procesador', etiqueta: 'Marca', valor: 'AMD', origen: 'erp_name' },
    { campo: 'ram_gb', grupo: 'Memoria', etiqueta: 'Capacidad', valor: 8, origen: 'ml' },
    { campo: 'gpu_modelo', grupo: 'Placa de video', etiqueta: 'Modelo', valor: null, origen: null },
  ],
  completos: 2,
  total: 3,
  can_edit: true,
  ...over,
});

const vinculo = (over = {}) => ({ item_id: 455, origen: null, tn: null, can_edit: true, ...over });

beforeEach(() => {
  vi.clearAllMocks();
  productoMaestroAPI.leer.mockResolvedValue({ data: maestro() });
  productoMaestroAPI.guardar.mockImplementation(() => Promise.resolve({ data: maestro() }));
  productoTnVinculosAPI.leer.mockResolvedValue({ data: vinculo() });
  productoTnVinculosAPI.candidatos.mockResolvedValue({ data: [] });
  productoMarcasAPI.listar.mockResolvedValue({ data: [{ id: 12, nombre: 'TP-LINK', activa: true }, { id: 7, nombre: 'ASUS', activa: true }] });
  productoCategoriasAPI.listar.mockResolvedValue({
    data: [
      { id: 61, nombre: 'CONECTIVIDAD', activa: true, subcategorias: [{ id: 3855, nombre: 'ANTENAS WIFI', activa: true }] },
      { id: 46, nombre: 'NOTEBOOK', activa: true, subcategorias: [{ id: 3901, nombre: 'NOTEBOOKS', activa: true }] },
    ],
  });
  productoSpecsAPI.valores.mockResolvedValue({ data: [] });
  productoSpecsAPI.campos.mockResolvedValue({
    data: [
      { nombre: 'cpu_marca', tipo: 'categorico', unidad: null },
      { nombre: 'ram_gb', tipo: 'numerico', unidad: 'GB' },
      { nombre: 'gpu_modelo', tipo: 'categorico', unidad: null },
    ],
  });
});

const field = (label) => screen.getByLabelText(label, { selector: 'input,select,textarea' });

describe('Ficha: Mercado tab (Nubimetrics, PR4)', () => {
  it('shows the Mercado tab only with nubimetrics.ver, and asks Nubimetrics only on "Buscar en el mercado"', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} verMercado />);
    await user.click(await screen.findByRole('tab', { name: 'Mercado' }));
    expect(screen.getByLabelText('Título')).toHaveValue('UB500');
    expect(screen.getByLabelText('Marca')).toHaveValue('TP-LINK');
    expect(nubimetricsAPI.mercado).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /guardar/i })).toBeInTheDocument(); // the ficha stays editable
  });

  it('has no Mercado tab without the permission', async () => {
    render(<FichaProducto itemId={455} />);
    expect(await screen.findByRole('tab', { name: 'General' })).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Mercado' })).not.toBeInTheDocument();
  });
});

describe('Ficha: general fields over GBP', () => {
  it('shows an override with its GBP value and saves only what changed', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    expect(await screen.findByRole('heading', { name: 'Adaptador Bluetooth 5.0 TP-Link UB500 Nano USB' })).toBeInTheDocument();
    expect(screen.getByText('GBP: BLUETOOTH TPLINK NANO USB UB500 BT 5.0')).toBeInTheDocument();
    expect(screen.getByText('item 455 · CONECTIVIDAD / ANTENAS WIFI · TP-LINK · 3 MLA')).toBeInTheDocument();

    const guardar = screen.getByRole('button', { name: 'Guardar' });
    expect(guardar).toBeDisabled();

    await user.clear(field('Peso'));
    await user.type(field('Peso'), '40');
    expect(screen.getByRole('button', { name: 'Guardar 1 cambio' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: 'Guardar 1 cambio' }));

    expect(productoMaestroAPI.guardar).toHaveBeenCalledWith(455, { peso_g: '40' });
    expect(productoSpecsAPI.guardar).not.toHaveBeenCalled();
  });

  it('"Volver al valor de GBP" drops the override at once', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    await user.click(await screen.findByRole('button', { name: 'Volver al valor de GBP' }));

    expect(productoMaestroAPI.guardar).toHaveBeenCalledWith(455, { nombre: null });
  });

  it('a cleared field goes back to GBP (null)', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    await user.clear(await screen.findByLabelText('Nombre'));
    await user.click(screen.getByRole('button', { name: 'Guardar 1 cambio' }));

    expect(productoMaestroAPI.guardar).toHaveBeenCalledWith(455, { nombre: null });
  });

  it('picks the brand from the brands master and sends its id', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    await screen.findByRole('option', { name: 'ASUS' });
    await user.selectOptions(field('Marca'), 'ASUS');
    await user.click(screen.getByRole('button', { name: 'Guardar 1 cambio' }));

    expect(productoMaestroAPI.guardar).toHaveBeenCalledWith(455, { marca_id: 7 });
  });

  it('a category without active subcategories cannot be saved', async () => {
    const user = userEvent.setup();
    productoCategoriasAPI.listar.mockResolvedValue({
      data: [
        { id: 61, nombre: 'CONECTIVIDAD', activa: true, subcategorias: [{ id: 3855, nombre: 'ANTENAS WIFI', activa: true }] },
        { id: 80, nombre: 'VARIOS', activa: true, subcategorias: [{ id: 4001, nombre: 'OTROS', activa: false }] },
      ],
    });
    render(<FichaProducto itemId={455} />);

    await screen.findByRole('option', { name: 'VARIOS' });
    await user.selectOptions(field('Categoría'), 'VARIOS');

    expect(screen.getByText('VARIOS no tiene subcategorías activas: elegí otra categoría')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Guardar/ })).toBeDisabled();
  });

  it('integer fields open the numeric keyboard, decimal ones the decimal one', async () => {
    render(<FichaProducto itemId={455} />);
    await screen.findByDisplayValue('180');
    expect(field('Garantía')).toHaveAttribute('inputmode', 'numeric');
    expect(field('Peso')).toHaveAttribute('inputmode', 'decimal');
  });

  it('units per box need Depósitos: read-only without it, sent as a number with it', async () => {
    productoMaestroAPI.leer.mockResolvedValueOnce({ data: maestro({ unidades_caja: 20, can_edit_unidades: false }) });
    const { unmount } = render(<FichaProducto itemId={455} />);
    expect(await screen.findByLabelText('Unidades por caja')).toBeDisabled();
    expect(screen.getByText('Mismo dato que Gestión Full · editar requiere Depósitos')).toBeInTheDocument();
    expect(screen.getByText('Gestión Full')).toBeInTheDocument();
    unmount();

    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    await user.type(await screen.findByLabelText('Unidades por caja'), '12');
    await user.click(screen.getByRole('button', { name: 'Guardar 1 cambio' }));

    expect(productoMaestroAPI.guardar).toHaveBeenCalledWith(455, { unidades_caja: 12 });
  });

  it('a general field the server does not send shows as without data', async () => {
    const { alto_cm: _omitido, ...campos } = maestro().campos;
    productoMaestroAPI.leer.mockResolvedValue({ data: maestro({ campos }) });
    render(<FichaProducto itemId={455} />);
    expect(await screen.findByDisplayValue('180')).toBeInTheDocument();
    expect(field('Alto')).toHaveValue('');
  });

  it('decimal fields keep only digits and the decimal separator', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const peso = await screen.findByDisplayValue('35');
    await user.clear(peso);
    await user.type(peso, 'abc2,5g');
    expect(peso).toHaveValue('2,5');
  });

  it('without edit permission every field is read-only', async () => {
    productoMaestroAPI.leer.mockResolvedValueOnce({ data: maestro({ can_edit: false, can_edit_unidades: false }) });
    render(<FichaProducto itemId={455} />);

    expect(await screen.findByLabelText('Nombre')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Volver al valor de GBP' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Título ML')).toBeDisabled();
  });

  it('shows the server reason when the save is refused', async () => {
    productoMaestroAPI.guardar.mockRejectedValueOnce(
      Object.assign(new Error('HTTP 422'), {
        response: { status: 422, data: { error: { code: 'error', message: 'La subcategoría no es de esa categoría' } } },
      }),
    );
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    await user.type(await screen.findByLabelText('Garantía'), '0');
    await user.click(screen.getByRole('button', { name: 'Guardar 1 cambio' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('La subcategoría no es de esa categoría');
  });
});

describe('Ficha: titles and descriptions', () => {
  it('"Tomar de" picks a source; typing makes it an own text', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    const titulo = await screen.findByLabelText('Título ML');
    const bloque = titulo.closest('[data-texto]');
    expect(within(bloque).getByRole('button', { name: 'Publicación MLA1442876593' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(bloque).getByText('Sigue a la publicación mientras no se edite')).toBeInTheDocument();

    await user.click(within(bloque).getByRole('button', { name: 'GBP' }));
    expect(titulo).toHaveValue('Adaptador Bluetooth Ub400');
    expect(within(bloque).getByText('Texto de GBP: se actualiza con la sincronización de GBP')).toBeInTheDocument();

    const desc = screen.getByLabelText('Descripción web');
    await user.clear(desc);
    await user.type(desc, 'Texto nuevo');
    expect(within(desc.closest('[data-texto]')).getByRole('button', { name: 'Texto propio' })).toHaveAttribute('aria-pressed', 'true');

    await user.click(screen.getByRole('button', { name: 'Guardar 2 cambios' }));
    expect(productoMaestroAPI.guardar).toHaveBeenCalledWith(455, {
      textos: { titulo_ml: { fuente: 'gbp' }, descripcion_web: { fuente: 'propio', texto: 'Texto nuevo' } },
    });
  });

  it('a source without text is not offered', async () => {
    render(<FichaProducto itemId={455} />);
    const bloque = (await screen.findByLabelText('Título ML')).closest('[data-texto]');
    expect(within(bloque).queryByRole('button', { name: 'Tienda Nube' })).not.toBeInTheDocument();
  });
});

describe('Ficha: Tienda Nube as a description source', () => {
  const chips = (bloque) =>
    within(bloque)
      .getAllByRole('button')
      .map((b) => b.textContent);

  it('both descriptions always offer Tienda Nube, in the mock order, even without its text', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    const ml = (await screen.findByLabelText('Descripción ML')).closest('[data-texto]');
    const web = screen.getByLabelText('Descripción web').closest('[data-texto]');
    expect(chips(ml)).toEqual(['Publicación MLA1442876593', 'Tienda Nube', 'GBP', 'Texto propio']);
    expect(chips(web)).toEqual(['Tienda Nube', 'Publicación MLA1442876593', 'GBP', 'Texto propio']);

    await user.click(within(web).getByRole('button', { name: 'Tienda Nube' }));
    expect(screen.getByLabelText('Descripción web')).toHaveValue('');
    expect(screen.getByLabelText('Descripción web')).toHaveAttribute(
      'placeholder',
      'Sin descripción en Tienda Nube: llega con la sincronización de TN',
    );
  });

  it('with its text, Tienda Nube gives the plain text for ML and the HTML for the web', async () => {
    const base = maestro();
    productoMaestroAPI.leer.mockResolvedValue({
      data: maestro({
        textos: {
          ...base.textos,
          descripcion_ml: { ...base.textos.descripcion_ml, fuentes: { ...base.textos.descripcion_ml.fuentes, tn: 'Bluetooth 5.0 nano' } },
          descripcion_web: { ...base.textos.descripcion_web, fuentes: { ...base.textos.descripcion_web.fuentes, tn: '<p>Bluetooth 5.0 nano</p>' } },
        },
      }),
    });
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    const ml = (await screen.findByLabelText('Descripción ML')).closest('[data-texto]');
    const web = screen.getByLabelText('Descripción web').closest('[data-texto]');
    expect(chips(ml)).toEqual(['Publicación MLA1442876593', 'Tienda Nube', 'GBP', 'Texto propio']);
    expect(chips(web)).toEqual(['Tienda Nube', 'Publicación MLA1442876593', 'GBP', 'Texto propio']);

    await user.click(within(ml).getByRole('button', { name: 'Tienda Nube' }));
    await user.click(within(web).getByRole('button', { name: 'Tienda Nube' }));
    expect(screen.getByLabelText('Descripción ML')).toHaveValue('Bluetooth 5.0 nano');
    expect(screen.getByLabelText('Descripción web')).toHaveValue('<p>Bluetooth 5.0 nano</p>');
  });
});

describe('Ficha: failed reads say so', () => {
  it('a failed read of brands and categories is reported', async () => {
    productoCategoriasAPI.listar.mockRejectedValue(new Error('HTTP 500'));
    render(<FichaProducto itemId={455} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar las marcas y categorías: solo se ve el valor actual');
  });

  it('a save does not hide that brands and categories failed to load', async () => {
    productoCategoriasAPI.listar.mockRejectedValue(new Error('HTTP 500'));
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    await screen.findByText(/No se pudieron cargar las marcas y categorías/);

    await user.type(screen.getByLabelText('Garantía'), '0');
    await user.click(screen.getByRole('button', { name: 'Guardar 1 cambio' }));

    await waitFor(() => expect(productoMaestroAPI.guardar).toHaveBeenCalled());
    expect(screen.getByText('No se pudieron cargar las marcas y categorías: solo se ve el valor actual')).toBeInTheDocument();
  });

  it('two failed reads are both reported', async () => {
    productoMaestroAPI.leer.mockResolvedValue({ data: maestro({ item_id: 4874, tipo_specs: 'notebook' }) });
    productoSpecsAPI.leer.mockResolvedValue({ data: specs() });
    productoSpecsAPI.campos.mockRejectedValue(new Error('HTTP 500'));
    productoCategoriasAPI.listar.mockRejectedValue(new Error('HTTP 500'));
    render(<FichaProducto itemId={4874} />);
    expect(await screen.findByText('No se pudieron cargar los tipos de las specs')).toBeInTheDocument();
    expect(await screen.findByText('No se pudieron cargar las marcas y categorías: solo se ve el valor actual')).toBeInTheDocument();
  });

  it('a failed read of the spec types is reported', async () => {
    productoMaestroAPI.leer.mockResolvedValue({ data: maestro({ item_id: 4874, tipo_specs: 'notebook' }) });
    productoSpecsAPI.leer.mockResolvedValue({ data: specs() });
    productoSpecsAPI.campos.mockRejectedValue(new Error('HTTP 500'));
    render(<FichaProducto itemId={4874} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar los tipos de las specs');
  });

  it('a failed read of the Tienda Nube link claims no status', async () => {
    productoTnVinculosAPI.leer.mockRejectedValue(new Error('HTTP 500'));
    render(<FichaProducto itemId={455} />);
    expect(await screen.findByText('No se pudo leer el vínculo con Tienda Nube')).toBeInTheDocument();
    const lectura = screen.getByRole('group', { name: /Precio, stock y canales/ });
    expect(within(lectura).queryByText('No publicado')).not.toBeInTheDocument();
    expect(within(lectura).getByText('Tienda Nube').nextSibling).toHaveTextContent('—');
  });
});

describe('Ficha: read-only data', () => {
  it('shows cost, VAT, stock, list price, supplier, publications and Tienda Nube', async () => {
    render(<FichaProducto itemId={455} />);
    const lectura = await screen.findByRole('group', { name: /Precio, stock y canales/ });
    expect(within(lectura).getByText('USD 4,66')).toBeInTheDocument();
    expect(within(lectura).getByText('10,5 %')).toBeInTheDocument();
    expect(within(lectura).getByText('964')).toBeInTheDocument();
    expect(within(lectura).getByText('$ 11.999')).toBeInTheDocument();
    expect(within(lectura).getByText('3 vinculadas')).toBeInTheDocument();
    expect(within(lectura).getByText('No publicado')).toBeInTheDocument();
  });

  it('marks the list price with the badge when the rule set it, and nothing for a normal price', async () => {
    const base = maestro();
    const origin = { kind: 'average', markup: 22, price: 11999, since: '2026-12-21T12:00:00Z', reasons: ['no_stock'], average_sales_count: 6 };
    productoMaestroAPI.leer.mockResolvedValue({ data: { ...base, lectura: { ...base.lectura, clasica_origin: origin } } });
    const { unmount } = render(<FichaProducto itemId={455} />);
    const lectura = await screen.findByRole('group', { name: /Precio, stock y canales/ });
    expect(within(lectura).getByText('Prom.')).toHaveAttribute('data-clasica-origin', 'average');
    unmount();
    productoMaestroAPI.leer.mockResolvedValue({ data: { ...base, lectura: { ...base.lectura, clasica_origin: null } } });
    render(<FichaProducto itemId={455} />);
    const normal = await screen.findByRole('group', { name: /Precio, stock y canales/ });
    expect(within(normal).getByText('$ 11.999')).toBeInTheDocument();
    expect(normal.querySelector('[data-clasica-origin]')).toBeNull();
  });

  it('without productos.ver_costos the list cost comes null and reads "—"; the costo SI still shows', async () => {
    const base = maestro();
    productoMaestroAPI.leer.mockResolvedValue({ data: { ...base, lectura: { ...base.lectura, costo: null } } });
    render(<FichaProducto itemId={455} />);
    const lectura = await screen.findByRole('group', { name: /Precio, stock y canales/ });
    expect(within(lectura).getByText('Costo').nextSibling).toHaveTextContent('—');
    expect(within(lectura).queryByText('USD 4,66')).not.toBeInTheDocument();
    expect(within(lectura).getByText('USD 3,80')).toBeInTheDocument();
  });
});

describe('Ficha: Tienda Nube link', () => {
  const TN = { tn_product_id: 338251994, nombre: 'Adaptador Bluetooth TP-Link UB500', skus: ['4897098683446'], precio: 15999, published: true, item_id: 455 };

  it('shows the automatic link and unlinks it by hand', async () => {
    productoTnVinculosAPI.leer.mockResolvedValue({ data: vinculo({ origen: 'sku', tn: TN }) });
    productoTnVinculosAPI.vincular.mockResolvedValue({ data: vinculo({ origen: 'manual', tn: null }) });
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    expect(await screen.findByText('Adaptador Bluetooth TP-Link UB500')).toBeInTheDocument();
    expect(screen.getByText('producto 338251994 · SKU 4897098683446 · $ 15.999 · publicado')).toBeInTheDocument();
    expect(screen.getByText('Automático por SKU')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Desvincular' }));
    expect(productoTnVinculosAPI.vincular).toHaveBeenCalledWith(455, null);
    expect(await screen.findByText('Sin producto de Tienda Nube vinculado')).toBeInTheDocument();
  });

  it('the read-only Tienda Nube status follows the product linked on screen', async () => {
    productoTnVinculosAPI.leer.mockResolvedValue({ data: vinculo({ origen: 'sku', tn: TN }) });
    productoTnVinculosAPI.vincular.mockResolvedValue({ data: vinculo({ origen: 'manual', tn: { ...TN, published: false } }) });
    productoTnVinculosAPI.candidatos.mockResolvedValue({ data: [{ ...TN, published: false, item_id: null, motivo: 'ean' }] });
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);
    const lectura = await screen.findByRole('group', { name: /Precio, stock y canales/ });
    expect(await within(lectura).findByText('Publicado')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Cambiar' }));
    await user.click(await screen.findByRole('button', { name: 'Vincular' }));

    expect(await within(lectura).findByText('No publicado')).toBeInTheDocument();
  });

  it('suggests candidates, searches and links one', async () => {
    productoTnVinculosAPI.candidatos.mockImplementation((id, q) =>
      Promise.resolve({ data: q ? [{ ...TN, item_id: null, motivo: 'busqueda' }] : [{ ...TN, item_id: null, motivo: 'ean' }] }),
    );
    productoTnVinculosAPI.vincular.mockResolvedValue({ data: vinculo({ origen: 'manual', tn: TN }) });
    const user = userEvent.setup();
    render(<FichaProducto itemId={455} />);

    await user.click(await screen.findByRole('button', { name: 'Vincular' }));
    expect(await screen.findByText('Sugeridos por EAN o nombre')).toBeInTheDocument();
    expect(screen.getByText('Mismo EAN')).toBeInTheDocument();
    expect(screen.getByText('producto 338251994 · SKU 4897098683446 · sin vincular')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Buscar producto de Tienda Nube'), 'ub500');
    await waitFor(() => expect(productoTnVinculosAPI.candidatos).toHaveBeenLastCalledWith(455, 'ub500'));
    expect(await screen.findByText('Resultados')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Vincular' }));
    expect(productoTnVinculosAPI.vincular).toHaveBeenCalledWith(455, 338251994);
    expect(await screen.findByText('Manual')).toBeInTheDocument();
  });
});

describe('Ficha: specs of notebooks and PCs', () => {
  beforeEach(() => {
    productoMaestroAPI.leer.mockResolvedValue({ data: maestro({ item_id: 4874, tipo_specs: 'notebook' }) });
    productoSpecsAPI.leer.mockResolvedValue({ data: specs() });
    productoSpecsAPI.guardar.mockResolvedValue({ data: specs() });
  });

  it('the specs tab is off for a product that is not a notebook or a PC', async () => {
    productoMaestroAPI.leer.mockResolvedValue({ data: maestro() });
    render(<FichaProducto itemId={455} />);
    expect(await screen.findByRole('tab', { name: /Specs técnicas/ })).toBeDisabled();
    expect(productoSpecsAPI.leer).not.toHaveBeenCalled();
  });

  it('the tabs control their panel and move with the arrow keys', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);

    const general = await screen.findByRole('tab', { name: 'General' });
    const specsTab = await screen.findByRole('tab', { name: /Specs técnicas/ });
    await waitFor(() => expect(specsTab).toBeEnabled());
    expect(screen.getByRole('tabpanel', { name: 'General' })).toHaveAttribute('id', general.getAttribute('aria-controls'));

    general.focus();
    await user.keyboard('{ArrowRight}');

    expect(specsTab).toHaveFocus();
    expect(specsTab).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tabpanel', { name: /Specs técnicas/ })).toBeInTheDocument();
  });

  it('shows each origin, edits by hand and marks "No aplica", saved in one PUT', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);

    await user.click(await screen.findByRole('tab', { name: 'Specs técnicas 2 / 3' }));
    expect(screen.getByRole('group', { name: 'Procesador 1 / 1' })).toBeInTheDocument();

    const cpu = screen.getByLabelText('Procesador Marca');
    expect(within(cpu.closest('[data-spec]')).getByText('ERP')).toBeInTheDocument();
    await user.clear(cpu);
    await user.type(cpu, 'Intel');
    expect(within(cpu.closest('[data-spec]')).getByText('Manual · sin guardar')).toBeInTheDocument();

    const gpu = screen.getByLabelText('Placa de video Modelo');
    await user.click(within(gpu.closest('[data-spec]')).getByRole('checkbox', { name: 'No aplica' }));
    expect(gpu).toBeDisabled();
    expect(gpu).toHaveAttribute('placeholder', 'No aplica');

    await user.click(screen.getByRole('button', { name: 'Guardar 2 cambios' }));
    expect(productoSpecsAPI.guardar).toHaveBeenCalledWith(4874, { valores: { cpu_marca: 'Intel' }, no_aplica: { gpu_modelo: true } });
    expect(productoMaestroAPI.guardar).not.toHaveBeenCalled();
  });

  const dato = (label) => within(screen.getByLabelText(label).closest('[data-spec]'));
  const conRam = (over) => specs({ campos: specs().campos.map((c) => (c.campo === 'ram_gb' ? { ...c, ...over } : c)) });
  const FIJA = { origen: 'manual', fijo: { usuario: 'Ana', fecha: '2026-12-30T15:00:00Z' } };

  it('"Fijar" saves the value on screen at once, says who fixed it, and keeps the pending edits', async () => {
    productoSpecsAPI.guardar.mockResolvedValue({ data: conRam(FIJA) });
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);
    await user.click(await screen.findByRole('tab', { name: /Specs técnicas/ }));
    await user.type(screen.getByLabelText('Placa de video Modelo'), 'RTX 4050');

    await user.click(screen.getByRole('button', { name: 'Fijar Memoria Capacidad' }));

    expect(productoSpecsAPI.guardar).toHaveBeenCalledWith(4874, { valores: { ram_gb: 8 }, no_aplica: {} });
    expect(await dato('Memoria Capacidad').findByText('Fijo · Ana, 30/12/2026')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Fijar Memoria Capacidad' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Placa de video Modelo')).toHaveValue('RTX 4050');
    expect(screen.getByRole('button', { name: 'Guardar 1 cambio' })).toBeEnabled();
  });

  it('"Soltar" gives a fixed datum back to the automatic load', async () => {
    productoSpecsAPI.leer.mockResolvedValue({ data: conRam(FIJA) });
    productoSpecsAPI.soltar.mockResolvedValue({ data: conRam({ valor: 16 }) });
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);
    await user.click(await screen.findByRole('tab', { name: /Specs técnicas/ }));

    await user.click(screen.getByRole('button', { name: 'Soltar Memoria Capacidad' }));

    expect(productoSpecsAPI.soltar).toHaveBeenCalledWith(4874, 'ram_gb');
    expect(await screen.findByRole('button', { name: 'Fijar Memoria Capacidad' })).toBeInTheDocument();
    expect(screen.getByLabelText('Memoria Capacidad')).toHaveValue('16');
  });

  it('says why a datum could not be released', async () => {
    productoSpecsAPI.leer.mockResolvedValue({ data: conRam({ origen: 'manual', fijo: null }) });
    productoSpecsAPI.soltar.mockRejectedValue({ response: { data: { error: { message: 'ram_gb: quedaría vacío' } } } });
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);
    await user.click(await screen.findByRole('tab', { name: /Specs técnicas/ }));

    expect(dato('Memoria Capacidad').getByText('Fijo · a mano')).toBeInTheDocument(); // loaded without a record of who
    await user.click(screen.getByRole('button', { name: 'Soltar Memoria Capacidad' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('quedaría vacío');
  });

  it('offers to fix neither an empty datum, nor one being edited, nor one that does not apply', async () => {
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);
    await user.click(await screen.findByRole('tab', { name: /Specs técnicas/ }));

    expect(screen.queryByRole('button', { name: 'Fijar Placa de video Modelo' })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText('Memoria Capacidad'), '0');
    expect(screen.queryByRole('button', { name: 'Fijar Memoria Capacidad' })).not.toBeInTheDocument(); // saving it fixes it
    await user.click(dato('Procesador Marca').getByRole('checkbox', { name: 'No aplica' }));
    expect(screen.queryByRole('button', { name: 'Fijar Procesador Marca' })).not.toBeInTheDocument();
  });

  it('a datum a person left empty is fixed too, and can be released', async () => {
    productoSpecsAPI.leer.mockResolvedValue({ data: conRam({ ...FIJA, valor: null }) });
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);
    await user.click(await screen.findByRole('tab', { name: /Specs técnicas/ }));

    expect(dato('Memoria Capacidad').getByText('Fijo · Ana, 30/12/2026')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Soltar Memoria Capacidad' })).toBeEnabled();
  });

  it('without the permission it says what is fixed, with no buttons', async () => {
    productoSpecsAPI.leer.mockResolvedValue({ data: { ...conRam(FIJA), can_edit: false } });
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);
    await user.click(await screen.findByRole('tab', { name: /Specs técnicas/ }));

    expect(dato('Memoria Capacidad').getByText('Fijo · Ana, 30/12/2026')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^(Fijar|Soltar)/ })).not.toBeInTheDocument();
  });

  it('"Precargar de nuevo" waits while a save is in flight', async () => {
    productoSpecsAPI.guardar.mockReturnValue(new Promise(() => {}));
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);
    await user.click(await screen.findByRole('tab', { name: /Specs técnicas/ }));
    await user.click(screen.getAllByRole('checkbox', { name: 'No aplica' }).at(-1));
    await user.click(screen.getByRole('button', { name: /^Guardar 1/ }));

    expect(screen.getByRole('button', { name: 'Precargar de nuevo' })).toBeDisabled();
  });

  it('"Precargar de nuevo" re-pre-loads the product', async () => {
    productoSpecsAPI.precargar.mockResolvedValue({ data: specs({ completos: 3 }) });
    const user = userEvent.setup();
    render(<FichaProducto itemId={4874} />);

    await user.click(await screen.findByRole('tab', { name: /Specs técnicas/ }));
    await user.click(screen.getByRole('button', { name: 'Precargar de nuevo' }));

    expect(productoSpecsAPI.precargar).toHaveBeenCalledWith(4874);
    expect(await screen.findByRole('tab', { name: 'Specs técnicas 3 / 3' })).toBeInTheDocument();
  });
});

describe('Ficha: a notebook base and its variants (abm-variantes)', () => {
  const COD = '199271947425';
  const variante = (over = {}) => ({
    item_id: 101,
    codigo: `${COD}-32WH`,
    descripcion: 'NB LENOVO V15 32GB W11H',
    sufijo: '32WH',
    entendido: true,
    contradice: false,
    hereda: true,
    nombra: ['ram_gb', 'so_nombre', 'so_edicion'],
    fijos: ['ram_gb', 'so_nombre', 'so_edicion'],
    faltan: [],
    ram_gb: 32,
    disco_gb: 1024,
    so_nombre: 'Windows',
    so_edicion: 'Home',
    ...over,
  });
  const CAMPOS = [
    { campo: 'cpu_modelo', grupo: 'Procesador', etiqueta: 'Modelo', valor: '13620H', origen: 'ml' },
    { campo: 'ram_gb', grupo: 'Memoria', etiqueta: 'Capacidad', valor: 16, origen: 'ml' },
    { campo: 'disco_gb', grupo: 'Almacenamiento', etiqueta: 'Capacidad', valor: 1024, origen: 'ml' },
    { campo: 'so_nombre', grupo: 'Sistema operativo', etiqueta: 'Sistema', valor: 'FreeDOS', origen: 'erp_name' },
  ];
  const base = (over = {}) => specs({ item_id: 100, codigo: COD, campos: CAMPOS, avisos: [], variante_de: null, variantes: [variante()], ...over });
  const deLaVariante = (over = {}, campos = CAMPOS) =>
    specs({
      item_id: 101,
      codigo: `${COD}-32WH`,
      campos: campos.map((c) =>
        c.campo === 'ram_gb' ? { ...c, valor: 32, valor_base: 16, origen: 'codigo' } : { ...c, valor_base: c.valor, origen: 'base' },
      ),
      avisos: [],
      variantes: [],
      variante_de: { item_id: 100, codigo: COD, sufijo: '32WH', entendido: true, contradice: false, hereda: true, editables: [], ...over },
    });
  const abrir = async (data, tab, props = {}) => {
    productoMaestroAPI.leer.mockResolvedValue({ data: maestro({ item_id: data.item_id, tipo_specs: 'notebook' }) });
    productoSpecsAPI.leer.mockResolvedValue({ data });
    const user = userEvent.setup();
    render(<FichaProducto itemId={data.item_id} {...props} />);
    await user.click(await screen.findByRole('tab', { name: tab }));
    return user;
  };

  it('lists the variants with what each code changes, and marks the one a person has to load', async () => {
    const onAbrir = vi.fn();
    const rara = variante({
      item_id: 102, codigo: `${COD}-OB`, sufijo: 'OB', entendido: false, nombra: [], fijos: [], faltan: ['ram_gb', 'disco_gb', 'so_nombre'],
      ram_gb: null, disco_gb: null, so_nombre: null, so_edicion: null,
    });
    const user = await abrir(base({ variantes: [variante(), rara] }), 'Variantes 2', { onAbrir });

    const fila = screen.getByRole('row', { name: new RegExp(`${COD}-32WH`) });
    expect(within(fila).getAllByRole('cell').map((c) => c.textContent)).toEqual(['32 GB', '1 TB', 'Windows Home', '']);
    expect(within(fila).getByRole('checkbox', { name: `Sigue a la base: ${COD}-32WH` })).toBeChecked();
    expect(within(screen.getByRole('row', { name: new RegExp(`${COD}-OB`) })).getByText('No se entiende «OB»')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: `Cargar a mano ${COD}-OB` }));
    expect(onAbrir).toHaveBeenCalledWith(102);
  });

  it('says a variant does not follow its base yet, and one whose code and title contradict each other', async () => {
    const contradice = variante({ item_id: 103, codigo: `${COD}-WH`, sufijo: 'WH', contradice: true, faltan: ['so_nombre'], so_nombre: null, so_edicion: null });
    await abrir(base({ variantes: [variante({ hereda: false }), contradice] }), 'Variantes 2');

    expect(screen.getByRole('checkbox', { name: `Sigue a la base: ${COD}-32WH` })).not.toBeChecked();
    expect(screen.getByText('El título dice FreeDOS')).toBeInTheDocument();
  });

  it('the images are made in the base, and what it lacks is loaded in its specs', async () => {
    productoImagenesAPI.leer.mockResolvedValue({
      data: {
        foto: null, linea: null, procesador: null, pantalla: null, logo: null, logo_fabrica: false, falta: 'foto', listas: 0, can_edit: true,
        imagenes: [{ item_id: 100, codigo: COD, sufijo: null, problema: 'Falta procesador', cargar_en: 100, version: null }],
      },
    });
    const user = await abrir(base(), 'Imágenes');
    expect(productoImagenesAPI.leer).toHaveBeenCalledWith(100);
    await user.click(await screen.findByRole('button', { name: `Cargar a mano ${COD}` }));
    expect(screen.getByRole('tab', { name: /Specs técnicas/ })).toHaveAttribute('aria-selected', 'true');
  });

  it('where another product cannot be opened, the image of a variant offers no way to load it', async () => {
    productoImagenesAPI.leer.mockResolvedValue({
      data: {
        foto: null, linea: null, procesador: null, pantalla: null, logo: null, logo_fabrica: false, falta: 'foto', listas: 0, can_edit: true,
        imagenes: [{ item_id: 102, codigo: `${COD}-OB`, sufijo: 'OB', problema: 'Falta RAM', cargar_en: 102, version: null }],
      },
    });
    await abrir(base(), 'Imágenes');
    expect(await screen.findByText('Falta RAM')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Cargar a mano/ })).not.toBeInTheDocument();
  });

  it('a variant has no images tab', async () => {
    await abrir(deLaVariante(), /Specs técnicas/);
    expect(screen.queryByRole('tab', { name: 'Imágenes' })).not.toBeInTheDocument();
  });

  it('a product without variants has no such tab', async () => {
    await abrir(base({ variantes: [] }), /Specs técnicas/);
    expect(screen.queryByRole('tab', { name: /Variantes/ })).not.toBeInTheDocument();
  });

  it('before saving, a base says which variants change and which keep what their code says', async () => {
    const otra = variante({ item_id: 104, codigo: `${COD}-1T`, sufijo: '1T', nombra: ['disco_gb'], fijos: ['disco_gb'] });
    const vieja = variante({ item_id: 105, codigo: `${COD}-64`, sufijo: '64', hereda: false });
    const user = await abrir(base({ variantes: [variante(), otra, vieja] }), /Specs técnicas/);
    expect(screen.queryByRole('region', { name: 'Cambios en las variantes' })).not.toBeInTheDocument();

    await user.clear(screen.getByLabelText('Procesador Modelo'));
    await user.type(screen.getByLabelText('Procesador Modelo'), '210H');
    await user.clear(screen.getByLabelText('Memoria Capacidad'));
    await user.type(screen.getByLabelText('Memoria Capacidad'), '8');

    const aviso = screen.getByRole('region', { name: 'Cambios en las variantes' });
    expect(within(aviso).getByText('13620H → 210H')).toBeInTheDocument();
    expect(within(aviso).getByText('Las 2 variantes')).toBeInTheDocument();
    expect(within(aviso).getByText('16 GB → 8 GB')).toBeInTheDocument();
    expect(within(aviso).getByText('1 variante: -1T')).toBeInTheDocument();
    expect(within(aviso).getByText('No cambian: -32WH')).toBeInTheDocument();
  });

  it('names a variant by its whole code when it does not start with the base code', async () => {
    const deCombo = variante({ item_id: 106, codigo: '199251770203-32WH' });
    const user = await abrir(base({ variantes: [variante(), deCombo] }), /Specs técnicas/);
    await user.clear(screen.getByLabelText('Memoria Capacidad'));
    await user.type(screen.getByLabelText('Memoria Capacidad'), '8');
    expect(screen.getByText('No cambian: -32WH, 199251770203-32WH')).toBeInTheDocument();
  });

  it('a variant shows the base data read-only, with the base value under what its code changes', async () => {
    const onAbrir = vi.fn();
    const user = await abrir(deLaVariante(), /Specs técnicas/, { onAbrir });

    const ram = screen.getByLabelText('Memoria Capacidad');
    expect(ram).toHaveAttribute('readonly');
    expect(within(ram.closest('[data-spec]')).getByText('Código')).toBeInTheDocument();
    expect(within(ram.closest('[data-spec]')).getByText('Base: 16 GB')).toBeInTheDocument();
    expect(screen.getByLabelText('Procesador Modelo')).toHaveAttribute('readonly');
    expect(screen.queryByRole('checkbox', { name: 'No aplica' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Precargar de nuevo' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Abrir la base' }));
    expect(onAbrir).toHaveBeenCalledWith(100);
  });

  it('a variant says which data its base has fixed, and they are released there', async () => {
    const data = deLaVariante();
    data.campos = data.campos.map((c) => (c.campo === 'cpu_modelo' ? { ...c, fijo_en_la_base: true } : c));
    await abrir(data, /Specs técnicas/);
    expect(screen.getAllByText('Fijo en la base')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: /^(Fijar|Soltar)/ })).not.toBeInTheDocument();
  });

  it('stops asking once what the code does not settle is loaded', async () => {
    await abrir(deLaVariante({ sufijo: 'OB', entendido: false, editables: ['ram_gb', 'disco_gb', 'so_nombre', 'so_edicion'] }), /Specs técnicas/);
    expect(screen.getByText(/ya está cargado a mano/)).toBeInTheDocument();
    expect(screen.queryByText(/No se entiende/)).not.toBeInTheDocument();
  });

  it('a variant whose code is not understood takes RAM, disk and system by hand', async () => {
    productoSpecsAPI.guardar.mockResolvedValue({ data: deLaVariante() });
    const user = await abrir(
      deLaVariante(
        { sufijo: 'OB', entendido: false, editables: ['ram_gb', 'disco_gb', 'so_nombre', 'so_edicion'] },
        CAMPOS.map((c) => (c.campo === 'disco_gb' ? { ...c, valor: null } : c)),
      ),
      /Specs técnicas/,
    );
    expect(screen.getByText(/No se entiende «OB»/)).toBeInTheDocument();
    await user.clear(screen.getByLabelText('Memoria Capacidad'));
    await user.type(screen.getByLabelText('Memoria Capacidad'), '24');
    await user.click(screen.getByRole('button', { name: /^Guardar 1/ }));
    expect(productoSpecsAPI.guardar).toHaveBeenCalledWith(101, { valores: { ram_gb: '24' }, no_aplica: {} });
  });

  it('a variant that does not follow its base yet is edited as any product', async () => {
    await abrir(deLaVariante({ hereda: false, editables: ['cpu_modelo'] }, CAMPOS), /Specs técnicas/);
    expect(screen.getByLabelText('Procesador Modelo')).not.toHaveAttribute('readonly');
    expect(screen.getByRole('button', { name: 'Precargar de nuevo' })).toBeInTheDocument();
  });

  it('warns when the title of the base contradicts its specs', async () => {
    await abrir(base({ avisos: ['El título dice otro procesador'] }), /Specs técnicas/);
    expect(screen.getByText('El título dice otro procesador')).toBeInTheDocument();
  });
});

describe('Ficha: costo SI next to the list cost (sell-in-costo-si T3 PR 10)', () => {
  const lectura = (over) => ({ ...maestro().lectura, ...over });
  const valorDe = async (etiqueta) => (await screen.findByText(etiqueta, { selector: 'dt' })).nextElementSibling;

  it('shows the list cost and the costo SI, each in its currency', async () => {
    render(<FichaProducto itemId={455} />);

    expect((await valorDe('Costo')).textContent).toBe('USD 4,66');
    expect((await valorDe('Costo SI')).textContent).toBe('USD 3,80');
  });

  it('marks a list cost standing in for a missing costo SI', async () => {
    productoMaestroAPI.leer.mockResolvedValue({
      data: maestro({ lectura: lectura({ costo_si: 4.6606, costo_si_fuente: 'lista' }) }),
    });
    render(<FichaProducto itemId={455} />);

    expect((await valorDe('Costo SI')).textContent).toBe('USD 4,66 (de lista)');
  });

  it('says "Sin costo" when no cost is known, never 0', async () => {
    productoMaestroAPI.leer.mockResolvedValue({
      data: maestro({ lectura: lectura({ costo_si: null, costo_si_moneda: null, costo_si_fuente: null }) }),
    });
    render(<FichaProducto itemId={455} />);

    expect((await valorDe('Costo SI')).textContent).toBe('Sin costo');
  });
});
