/**
 * Preparación → Etiquetas ML: shipments grouped by size, then by product (or "Varios productos"), with units; print a
 * whole size batch, one product or a selection; Flex/Turbo/Colecta, address type and (Flex/Turbo only) zone filters;
 * optional zone / address type grouping levels. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import TabEtiquetasML from './TabEtiquetasML';
import { agrupar } from './etiquetasMlGrupos';
import api from '../services/api';
import { descargarZpl, listarImpresoras, printZpl } from '../services/zebraPrint';
import { mlPublicationsPresetsAPI } from '../services/mlPublicationsPresets';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../services/zebraPrint', () => ({
  ZEBRA_DESCARGA_URL: 'https://www.zebra.com/browser-print',
  ZEBRA_SSL_URL: 'https://127.0.0.1:9101/ssl_support',
  printZpl: vi.fn(),
  descargarZpl: vi.fn(),
  listarImpresoras: vi.fn(),
  guardarImpresora: vi.fn(),
  impresoraGuardada: vi.fn(() => null),
}));
vi.mock('../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: { list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
}));
const permisos = new Set();
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => permisos.has(p) }) }));

// The local calendar day, as the API writes dates (YYYY-MM-DD).
const dia = (offset = 0) => {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
const ddmm = (iso) => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;

const envio = (shipment_id, tamano, grupo, cantidad = 1, tipo = 'flex', domicilio = 'particular', zona = 'caba') => ({
  shipment_id,
  // The day ML expects it dispatched: the API lists only today's and late ones.
  fecha_despacho: dia(),
  tipo,
  domicilio,
  zona: tipo === 'colecta' ? null : zona,
  impreso: false,
  productos: [{ codigo: grupo === 'varios' ? 'A' : grupo, descripcion: `Prod ${grupo}`, cantidad }],
  unidades: cantidad,
  grupo,
  tamano,
});

const ENVIOS = [
  envio('1', 'chico', 'R1'),
  envio('2', 'chico', 'R1', 2),
  envio('3', 'chico', 'varios', 3),
  envio('4', 'grande', 'TV', 1, 'colecta'),
];

const MEZCLA = [
  envio('1', 'chico', 'R1', 1, 'flex', 'particular', 'cordon_1'),
  envio('2', 'chico', 'R1', 1, 'flex', 'comercial', 'caba'),
  envio('3', 'chico', 'R1', 1, 'flex', 'particular', 'interior'),
  envio('5', 'chico', 'R1', 1, 'flex', 'comercial', 'cordon_1'),
];

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  permisos.clear();
  api.get.mockResolvedValue({ data: ENVIOS });
  printZpl.mockResolvedValue({ method: 'zebra', success: true });
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
  mlPublicationsPresetsAPI.list.mockResolvedValue([]);
});

// Printing needs one tipo de envío: with "Todos" every print is off (etiquetas-preset-log-duplicada S4).
async function elegirFlex() {
  fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
}

// Every print first asks "¿Para cuándo?" (etiquetas-fecha-lote S2); "Hoy" is preselected.
async function confirmarFecha() {
  fireEvent.click(await screen.findByRole('button', { name: 'Imprimir' }));
}

// The dates the modal offers, as the API takes them (local calendar day).
const diaLocal = (offset = 0) => {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

describe('agrupar', () => {
  it('groups by size, then product, with "varios" last', () => {
    const [chico, grande] = agrupar(ENVIOS);
    expect(chico.key).toBe('chico');
    expect(chico.productos.map((p) => [p.key, p.envios.length])).toEqual([
      ['R1', 2],
      ['varios', 1],
    ]);
    expect(chico.productos[1].nombre).toBe('Varios productos');
    expect(grande.productos[0].nombre).toBe('TV — Prod TV');
  });
});

describe('agrupar with optional levels', () => {
  it('keeps size -> product when no level is on', () => {
    const [chico] = agrupar(MEZCLA);
    expect(chico.subgrupos).toHaveLength(1);
    expect(chico.subgrupos[0].label).toBeNull();
    expect(chico.subgrupos[0].productos.map((p) => [p.key, p.envios.length])).toEqual([['R1', 4]]);
  });

  it('adds zone and address type levels between size and product, in a fixed order', () => {
    const [porZona] = agrupar(MEZCLA, { zona: true });
    expect(porZona.subgrupos.map((g) => [g.label, g.envios.map((e) => e.shipment_id)])).toEqual([
      ['CABA', ['2']],
      ['Cordón 1', ['1', '5']],
      ['Interior / sin zona', ['3']],
    ]);
    const [ambos] = agrupar(MEZCLA, { zona: true, domicilio: true });
    expect(ambos.subgrupos.map((g) => g.label)).toEqual([
      'CABA · Comercial',
      'Cordón 1 · Comercial',
      'Cordón 1 · Particular',
      'Interior / sin zona · Particular',
    ]);
  });
});

describe('TabEtiquetasML', () => {
  it('shows each size with its shipments and units, and each product with its own', async () => {
    render(<TabEtiquetasML />);
    const chico = await screen.findByRole('region', { name: 'Chico' });
    expect(within(chico).getByText('· 3 envíos · 6 u.')).toBeInTheDocument();
    expect(within(chico).getByText('2 envíos · 3 u.')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Grande' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Mediano' })).not.toBeInTheDocument();
  });

  it('prints a whole size batch and reports what was loaded into Flex and Colecta', async () => {
    api.post.mockResolvedValue({
      data: {
        zpl: '^XA^XZ',
        impresos: ['1', '2', '3'],
        errores: [],
        carga_activa: true,
        flex: { nuevas: 2, duplicadas: 1, errores: 0 },
        colecta: null,
      },
    });
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    await waitFor(() => expect(printZpl).toHaveBeenCalledWith('^XA^XZ', 'lote-chico', { reintentable: true }));
    expect(api.post).toHaveBeenCalledWith('/preparacion/etiquetas-ml/imprimir', {
      shipment_ids: ['1', '2', '3'],
      fecha_envio: diaLocal(),
      tipo: 'flex',
      modo: 'lote',
      reimpresion: false,
      filtros: { incluir_impresos: false, tipo: 'flex' },
    });
    const estado = await screen.findByRole('status');
    expect(estado).toHaveTextContent('Impresas: 3 de 3');
    expect(estado).toHaveTextContent('Envíos Flex: 2 nuevas, 1 ya estaban');
  });

  it('prints one product, and a selection of single shipments', async () => {
    api.post.mockResolvedValue({ data: { zpl: 'z', impresos: ['4'], errores: [], carga_activa: false } });
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Colecta' }));
    const grande = await screen.findByRole('region', { name: 'Grande' });
    fireEvent.click(within(grande).getByRole('button', { name: /Imprimir producto/ }));
    await confirmarFecha();
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/preparacion/etiquetas-ml/imprimir',
        expect.objectContaining({ shipment_ids: ['4'], fecha_envio: diaLocal(), tipo: 'colecta', modo: 'lote' }),
      ),
    );

    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
    fireEvent.click(screen.getByLabelText('Seleccionar envío 2'));
    fireEvent.click(screen.getByRole('button', { name: /Imprimir seleccionadas \(1\)/ }));
    await confirmarFecha();
    await waitFor(() =>
      expect(api.post).toHaveBeenLastCalledWith(
        '/preparacion/etiquetas-ml/imprimir',
        expect.objectContaining({ shipment_ids: ['2'], fecha_envio: diaLocal(), tipo: 'flex', modo: 'seleccion' }),
      ),
    );
  });

  it('says why the labels were printed but not loaded', async () => {
    api.post.mockResolvedValue({
      data: {
        zpl: 'z',
        impresos: ['1'],
        errores: [{ shipment_id: '9', error: 'El envío no está listo para imprimir' }],
        carga_activa: true,
        carga_omitida: 'Se imprimió pero no se cargó: falta el permiso envios_flex.subir_etiquetas',
      },
    });
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote grande/ }));
    await confirmarFecha();
    const estado = await screen.findByRole('status');
    expect(estado).toHaveTextContent('falta el permiso envios_flex.subir_etiquetas');
    expect(estado).toHaveTextContent('9: El envío no está listo para imprimir');
  });

  it('filters by type, size and already printed through the API', async () => {
    render(<TabEtiquetasML />);
    await screen.findByRole('region', { name: 'Chico' });
    fireEvent.click(screen.getByRole('button', { name: 'Colecta' }));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: false, tipo: 'colecta' },
      }),
    );
    fireEvent.change(screen.getByLabelText('Tamaño'), { target: { value: 'grande' } });
    fireEvent.click(screen.getByLabelText('Incluir ya impresos'));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: true, tipo: 'colecta', tamano: 'grande' },
      }),
    );
  });

  it('filters by address type for every method, and by zone only for Flex and Turbo', async () => {
    render(<TabEtiquetasML />);
    await screen.findByRole('region', { name: 'Chico' });
    expect(screen.queryByLabelText('Zona')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Agrupar por zona' })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Tipo de domicilio'), { target: { value: 'comercial' } });
    fireEvent.click(screen.getByRole('button', { name: 'Flex' }));
    fireEvent.change(await screen.findByLabelText('Zona'), { target: { value: 'interior' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: false, tipo: 'flex', domicilio: 'comercial', zona: 'interior' },
      }),
    );
    expect(screen.getByRole('option', { name: 'Interior / sin zona' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Turbo' }));
    expect(screen.getByLabelText('Zona')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Colecta' }));
    expect(screen.queryByLabelText('Zona')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: false, tipo: 'colecta', domicilio: 'comercial' },
      }),
    );
  });

  it('shows each shipment its address type and, for Flex/Turbo, its zone', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Ver envíos de TV — Prod TV' }));
    fireEvent.click(screen.getByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
    const colecta = screen.getByLabelText('Seleccionar envío 4').closest('li');
    expect(within(colecta).getByText('Particular')).toBeInTheDocument();
    expect(within(colecta).queryByText('CABA')).not.toBeInTheDocument();
    const flex = screen.getByLabelText('Seleccionar envío 1').closest('li');
    expect(within(flex).getByText('Particular')).toBeInTheDocument();
    expect(within(flex).getByText('CABA')).toBeInTheDocument();
  });

  it('filtering does not split the view; grouping toggles add levels and their batch prints only that group', async () => {
    api.get.mockResolvedValue({ data: MEZCLA });
    api.post.mockResolvedValue({ data: { zpl: 'z', impresos: ['1', '5'], errores: [], carga_activa: false } });
    render(<TabEtiquetasML />);
    const chico = await screen.findByRole('region', { name: 'Chico' });
    expect(within(chico).queryByRole('region')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Flex' }));
    const porZona = await screen.findByRole('button', { name: 'Agrupar por zona' });
    expect(porZona).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(porZona);
    expect(porZona).toHaveAttribute('aria-pressed', 'true');
    const cordon1 = await screen.findByRole('region', { name: 'Chico · Cordón 1' });
    fireEvent.click(within(cordon1).getByRole('button', { name: /Imprimir lote cordón 1/ }));
    await confirmarFecha();
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/preparacion/etiquetas-ml/imprimir',
        expect.objectContaining({ shipment_ids: ['1', '5'], fecha_envio: diaLocal(), tipo: 'flex', modo: 'lote' }),
      ),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Agrupar por tipo' }));
    expect(await screen.findByRole('region', { name: 'Chico · Cordón 1 · Comercial' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Colecta' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Agrupar por zona' })).not.toBeInTheDocument());
    expect(screen.queryByRole('region', { name: /Cordón 1/ })).not.toBeInTheDocument();
  });
});

// ── Presets por mensajería, precio de venta ML e impresión directa (etiquetas-presets-mensajeria S1-S8) ──

const LOGISTICAS = [
  { id: 1, nombre: 'Moto Sur', activa: true },
  { id: 2, nombre: 'Camioneta', activa: true },
  { id: 3, nombre: 'Vieja', activa: false },
];
const conPrecio = (e, precio) => ({ ...e, precio });
const CON_PRECIOS = [conPrecio(envio('1', 'chico', 'R1'), '60001.00'), conPrecio(envio('2', 'chico', 'R1'), null)];
const PRESET_MOTO = {
  id: 10,
  vista: 'etiquetas_ml',
  nombre: 'Moto seguro',
  compartido: true,
  editable: false,
  payload: { columns: { visibility: {}, order: [] }, params: { tipo: 'flex', precio_max: '150000', mensajeria: '1' } },
};
const IMPRESO_OK = {
  data: { zpl: 'ZPL', impresos: ['1', '2'], errores: [], carga_activa: true, flex: null, lote_id: 'L1' },
};

function rutas({ envios = CON_PRECIOS, conflictos = [], asignacion = null } = {}) {
  api.get.mockImplementation(async (url) => ({ data: url === '/logisticas' ? LOGISTICAS : envios }));
  let lotes = 0;
  api.post.mockImplementation(async (url) => {
    if (url.endsWith('/mensajeria/conflictos')) return { data: { mensajeria: 'Moto Sur', cambiarian: conflictos } };
    if (url.endsWith('/mensajeria')) {
      return {
        data: asignacion ?? {
          mensajeria: 'Moto Sur',
          asignadas: ['1', '2'],
          conservadas: [],
          sin_etiqueta: [],
        },
      };
    }
    lotes += 1;
    // Every print gets its own batch: the first one is L1.
    return { data: { ...IMPRESO_OK.data, lote_id: `L${lotes}` } };
  });
}

async function abrirR1() {
  fireEvent.click(await screen.findByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
}

async function aplicarPreset(nombre) {
  fireEvent.click(await screen.findByRole('button', { name: /^Preset:/ }));
  fireEvent.click(await screen.findByRole('button', { name: `Aplicar ${nombre}` }));
}

const llamadasA = (sufijo) => api.post.mock.calls.filter(([url]) => url.endsWith(sufijo));

describe('TabEtiquetasML: precio de venta ML', () => {
  it('shows each shipment its order total, or "sin precio"', async () => {
    rutas();
    render(<TabEtiquetasML />);
    await abrirR1();
    const lista = screen.getByRole('list');
    expect(within(lista).getByText('$ 60.001')).toBeInTheDocument();
    expect(within(lista).getByText('sin precio')).toBeInTheDocument();
  });

  it('filters by a minimum and a maximum price through the API', async () => {
    rutas();
    render(<TabEtiquetasML />);
    fireEvent.change(await screen.findByLabelText('Precio de venta ML mínimo'), { target: { value: '20000' } });
    fireEvent.change(screen.getByLabelText('Precio de venta ML máximo'), { target: { value: '150000' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: false, precio_min: '20000', precio_max: '150000' },
      }),
    );
  });
});

describe('TabEtiquetasML: presets', () => {
  it('a negative or non-numeric price is not sent, and an error detail that is not text never breaks the tab', async () => {
    rutas();
    render(<TabEtiquetasML />);
    await screen.findByRole('button', { name: 'Ver envíos de R1 — Prod R1' });
    fireEvent.change(screen.getByLabelText('Precio de venta ML mínimo'), { target: { value: '-1' } });
    await new Promise((r) => setTimeout(r, 450));
    const params = api.get.mock.calls.filter(([url]) => url !== '/logisticas').map(([, c]) => c.params);
    expect(params.every((p) => !('precio_min' in p))).toBe(true);
    api.get.mockRejectedValue({ response: { status: 422, data: { detail: [{ loc: ['query'], msg: 'bad' }] } } });
    fireEvent.change(screen.getByLabelText('Precio de venta ML máximo'), { target: { value: '5' } });
    expect(await screen.findByRole('status')).toHaveTextContent('No se pudo cargar la lista');
  });

  it('applies a shared preset: its filters and its mensajería', async () => {
    rutas();
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    render(<TabEtiquetasML />);
    await aplicarPreset('Moto seguro');
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/preparacion/etiquetas-ml', {
        params: { incluir_impresos: false, tipo: 'flex', precio_max: '150000', logistica_id: 1 },
      }),
    );
    expect(screen.getByLabelText('Precio de venta ML máximo')).toHaveValue(150000);
    expect(screen.getByText('Mensajería al imprimir: Moto Sur')).toBeInTheDocument();
    expect(mlPublicationsPresetsAPI.list).toHaveBeenCalledWith('etiquetas_ml');
  });

  it('an operator applies presets but cannot save them', async () => {
    rutas();
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: /^Preset:/ }));
    expect(await screen.findByRole('button', { name: 'Aplicar Moto seguro' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar como nuevo' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Mensajería del preset')).not.toBeInTheDocument();
  });

  it('config saves a shared preset with every filter, the price range and one existing mensajería', async () => {
    permisos.add('envios_flex.config');
    rutas();
    mlPublicationsPresetsAPI.create.mockImplementation(async (body) => ({ ...body, id: 20, editable: true }));
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Turbo' }));
    fireEvent.change(screen.getByLabelText('Precio de venta ML máximo'), { target: { value: '90000' } });
    const mensajeria = await screen.findByLabelText('Mensajería del preset');
    // Only the active ones of the existing mensajerías, never free text.
    expect(within(mensajeria).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Sin mensajería',
      'Moto Sur',
      'Camioneta',
    ]);
    fireEvent.change(mensajeria, { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: /^Preset:/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Guardar como nuevo' }));
    expect(screen.queryByRole('radio', { name: 'Personal' })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Nombre'), { target: { value: 'Camioneta turbo' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(mlPublicationsPresetsAPI.create).toHaveBeenCalledWith({
        vista: 'etiquetas_ml',
        nombre: 'Camioneta turbo',
        compartido: true,
        payload: { columns: { visibility: {}, order: [] }, params: { tipo: 'turbo', precio_max: '90000', mensajeria: '2' } },
      }),
    );
  });
});

describe('TabEtiquetasML: mensajería del preset al imprimir', () => {
  it('without conflicts prints and then assigns the mensajería', async () => {
    rutas();
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    render(<TabEtiquetasML />);
    await aplicarPreset('Moto seguro');
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    await waitFor(() => expect(llamadasA('/mensajeria')).toHaveLength(1));
    expect(llamadasA('/mensajeria/conflictos')[0][1]).toEqual({ preset_id: 10, shipment_ids: ['1', '2'] });
    // Only the print batch the server recorded travels: never a list of shipments.
    expect(llamadasA('/mensajeria')[0][1]).toEqual({ lote_id: 'L1', preset_id: 10, sobrescribir: false });
    // The assignment comes after the labels are out.
    expect(printZpl.mock.invocationCallOrder[0]).toBeLessThan(
      api.post.mock.invocationCallOrder[api.post.mock.calls.findIndex(([url]) => url.endsWith('/mensajeria'))],
    );
    expect(await screen.findByRole('status')).toHaveTextContent('Mensajería Moto Sur: 2 asignadas');
  });

  it('asks once, with how many would change, before overwriting another mensajería', async () => {
    permisos.add('envios_flex.asignar_logistica');
    rutas({ conflictos: ['1'] });
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    render(<TabEtiquetasML />);
    await aplicarPreset('Moto seguro');
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    expect(await screen.findByText(/1 envío ya tiene otra mensajería/)).toBeInTheDocument();
    expect(llamadasA('/imprimir')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Cambiar a Moto Sur' }));
    await waitFor(() => expect(llamadasA('/mensajeria')).toHaveLength(1));
    expect(llamadasA('/mensajeria')[0][1].sobrescribir).toBe(true);
  });

  it('keeping the current mensajería prints and assigns only the rest', async () => {
    rutas({ conflictos: ['1'], asignacion: { mensajeria: 'Moto Sur', asignadas: ['2'], conservadas: ['1'], sin_etiqueta: [] } });
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    render(<TabEtiquetasML />);
    await aplicarPreset('Moto seguro');
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    fireEvent.click(await screen.findByRole('button', { name: 'Mantener la actual' }));
    await waitFor(() => expect(llamadasA('/mensajeria')).toHaveLength(1));
    expect(llamadasA('/mensajeria')[0][1].sobrescribir).toBe(false);
    expect(await screen.findByRole('status')).toHaveTextContent('1 conservaron la suya');
  });

  it('without the permission to assign logistics, the others keep theirs and only the rest get it', async () => {
    rutas({ conflictos: ['1'] });
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    render(<TabEtiquetasML />);
    await aplicarPreset('Moto seguro');
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    expect(await screen.findByText(/1 envío ya tiene otra mensajería/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cambiar a Moto Sur' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Mantener la actual' }));
    await waitFor(() => expect(llamadasA('/mensajeria')).toHaveLength(1));
    expect(llamadasA('/mensajeria')[0][1].sobrescribir).toBe(false);
  });

  it('without a preset nothing is assigned', async () => {
    rutas();
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    await waitFor(() => expect(printZpl).toHaveBeenCalled());
    expect(llamadasA('/mensajeria')).toHaveLength(0);
    expect(llamadasA('/mensajeria/conflictos')).toHaveLength(0);
  });
});

describe('TabEtiquetasML: impresión directa (S8)', () => {
  it('prints straight to the Zebra without waiting for a download', async () => {
    rutas();
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    await waitFor(() => expect(printZpl).toHaveBeenCalledWith('ZPL', 'lote-chico', { reintentable: true }));
    expect(await screen.findByText('Impresora: ZD420')).toBeInTheDocument();
  });

  it('when Browser Print asks to allow the site: tells the operator, retries, and assigns only after it prints', async () => {
    rutas();
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    printZpl.mockResolvedValueOnce({ method: 'none', success: false, estado: 'permiso' });
    render(<TabEtiquetasML />);
    await aplicarPreset('Moto seguro');
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    expect(await screen.findByText(/Aceptá el aviso de Zebra Browser Print/)).toBeInTheDocument();
    expect(llamadasA('/mensajeria')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Reintentar' }));
    await waitFor(() => expect(printZpl).toHaveBeenCalledTimes(2));
    expect(printZpl).toHaveBeenLastCalledWith('ZPL', 'lote-chico', { reintentable: true });
    // The retry resends the same labels: ML is not asked again.
    expect(llamadasA('/imprimir')).toHaveLength(1);
    await waitFor(() => expect(llamadasA('/mensajeria')).toHaveLength(1));
  });

  it('a failed send never loses the print: the download is offered and counts as printed', async () => {
    rutas();
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    printZpl.mockResolvedValueOnce({ method: 'none', success: false, estado: 'error_envio' });
    render(<TabEtiquetasML />);
    await aplicarPreset('Moto seguro');
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    fireEvent.click(await screen.findByRole('button', { name: 'Descargar .zpl' }));
    expect(descargarZpl).toHaveBeenCalledWith('ZPL', 'lote-chico');
    await waitFor(() => expect(llamadasA('/mensajeria')).toHaveLength(1));
  });

  it('a new print while another is pending keeps both, each with its own retry and download', async () => {
    rutas();
    printZpl.mockResolvedValue({ method: 'none', success: false, estado: 'error_envio' });
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    expect(await screen.findAllByRole('button', { name: 'Reintentar' })).toHaveLength(1);
    await abrirR1();
    fireEvent.click(await screen.findByRole('button', { name: 'Imprimir envío 1' }));
    await confirmarFecha();
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Reintentar' })).toHaveLength(2));
    // Downloading one leaves the other pending.
    fireEvent.click(screen.getAllByRole('button', { name: 'Descargar .zpl' })[0]);
    expect(descargarZpl).toHaveBeenCalledWith('ZPL', 'lote-chico');
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Reintentar' })).toHaveLength(1));
  });

  it('without Browser Print the file is downloaded and the guide is one click away', async () => {
    rutas();
    listarImpresoras.mockResolvedValue({ estado: 'no_disponible', impresoras: [] });
    printZpl.mockResolvedValueOnce({ method: 'download', success: true, estado: 'no_disponible' });
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    expect(await screen.findByRole('status')).toHaveTextContent('Se descargó el archivo .zpl');
    fireEvent.click(screen.getAllByRole('button', { name: 'Cómo instalar Zebra Browser Print' })[0]);
    expect(await screen.findByRole('link', { name: /Descargar Zebra Browser Print/ })).toHaveAttribute(
      'href',
      expect.stringContaining('zebra.com'),
    );
  });

  it('with several printers the chosen one is remembered on this PC', async () => {
    rutas();
    listarImpresoras.mockResolvedValue({
      estado: 'ok',
      impresoras: [
        { uid: 'z1', name: 'ZD420' },
        { uid: 'z2', name: 'GK420' },
      ],
    });
    const { guardarImpresora } = await import('../services/zebraPrint');
    render(<TabEtiquetasML />);
    fireEvent.change(await screen.findByLabelText('Impresora'), { target: { value: 'z2' } });
    expect(guardarImpresora).toHaveBeenCalledWith('z2');
  });
});

// ── Lote vs selección y "¿Para cuándo?" al imprimir (etiquetas-fecha-lote S1-S4) ──

describe('TabEtiquetasML: lote vs selección individual (S1)', () => {
  it('selecting single shipments disables every batch print, with the reason, until the selection is cleared', async () => {
    api.get.mockResolvedValue({ data: MEZCLA });
    render(<TabEtiquetasML />);
    await elegirFlex();
    await waitFor(() => expect(screen.getByRole('button', { name: /Imprimir lote chico/ })).toBeEnabled());
    fireEvent.click(await screen.findByRole('button', { name: 'Agrupar por zona' }));
    const cordon1 = await screen.findByRole('region', { name: 'Chico · Cordón 1' });
    const loteZona = within(cordon1).getByRole('button', { name: /Imprimir lote cordón 1/ });
    expect(loteZona).toBeEnabled();

    fireEvent.click(within(cordon1).getByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
    fireEvent.click(screen.getByLabelText('Seleccionar envío 1'));
    for (const boton of [screen.getByRole('button', { name: /Imprimir lote chico/ }), loteZona]) {
      expect(boton).toBeDisabled();
      expect(boton).toHaveAttribute('title', 'Hay envíos elegidos uno por uno: imprimí la selección o destildalos');
    }
    expect(screen.getByRole('button', { name: /Imprimir seleccionadas \(1\)/ })).toBeEnabled();

    fireEvent.click(screen.getByLabelText('Seleccionar envío 1'));
    expect(screen.getByRole('button', { name: /Imprimir lote chico/ })).toBeEnabled();
    expect(loteZona).toBeEnabled();
    expect(screen.getByRole('button', { name: /Imprimir lote chico/ })).not.toHaveAttribute('title');
  });
});

describe('TabEtiquetasML: ¿Para cuándo? (S2/S2c)', () => {
  it('every print asks first, with Hoy preselected; cancelling prints nothing', async () => {
    rutas();
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    expect(await screen.findByText('¿Para cuándo?')).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Hoy' })).toBeChecked();
    expect(screen.getByRole('radio', { name: 'Mañana' })).not.toBeChecked();
    expect(screen.getByRole('radio', { name: 'Elegir fecha' })).not.toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByText('¿Para cuándo?')).not.toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
    expect(printZpl).not.toHaveBeenCalled();
  });

  it('the chosen day goes with the print itself, the date the labels are loaded with', async () => {
    rutas();
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    fireEvent.click(await screen.findByRole('radio', { name: 'Mañana' }));
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir' }));
    await waitFor(() => expect(printZpl).toHaveBeenCalled());
    expect(llamadasA('/imprimir')).toEqual([
      [
        '/preparacion/etiquetas-ml/imprimir',
        expect.objectContaining({ shipment_ids: ['1', '2'], fecha_envio: diaLocal(1) }),
      ],
    ]);
  });

  it('"Elegir fecha" sends the picked day, and none before today can be picked', async () => {
    rutas();
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    fireEvent.click(await screen.findByRole('radio', { name: 'Elegir fecha' }));
    const dia = screen.getByLabelText('Fecha de envío');
    expect(dia).toHaveAttribute('min', diaLocal());
    expect(screen.getByRole('button', { name: 'Imprimir' })).toBeDisabled();
    fireEvent.change(dia, { target: { value: '2099-01-02' } });
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir' }));
    await waitFor(() => expect(llamadasA('/imprimir')).toHaveLength(1));
    expect(llamadasA('/imprimir')[0][1]).toMatchObject({ shipment_ids: ['1', '2'], fecha_envio: '2099-01-02' });
  });

  it('with a preset, the date chosen before the mensajería confirm is the one printed with', async () => {
    rutas({ conflictos: ['1'] });
    mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET_MOTO]);
    permisos.add('envios_flex.asignar_logistica');
    render(<TabEtiquetasML />);
    await aplicarPreset('Moto seguro');
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    fireEvent.click(await screen.findByRole('radio', { name: 'Mañana' }));
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Mantener la actual' }));
    await waitFor(() => expect(llamadasA('/imprimir')).toHaveLength(1));
    expect(llamadasA('/imprimir')[0][1].fecha_envio).toBe(diaLocal(1));
  });
});

describe('TabEtiquetasML: día de despacho', () => {
  const ENVIOS_DESPACHO = [
    { ...envio('1', 'chico', 'R1'), fecha_despacho: dia() },
    { ...envio('2', 'chico', 'R1'), fecha_despacho: dia(-2) },
    { ...envio('3', 'chico', 'R1'), fecha_despacho: null },
  ];

  it('shows each shipment its dispatch day, late ones marked, and the ones without one say so', async () => {
    api.get.mockResolvedValue({ data: ENVIOS_DESPACHO });
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
    const fila = (id) => screen.getByLabelText(`Seleccionar envío ${id}`).closest('li');
    expect(within(fila('1')).getByText(`Despacho ${ddmm(dia())}`)).toBeInTheDocument();
    expect(within(fila('1')).queryByText(/atrasado/)).not.toBeInTheDocument();
    expect(within(fila('2')).getByText(`Despacho ${ddmm(dia(-2))} · atrasado`)).toBeInTheDocument();
    expect(within(fila('3')).getByText('Sin fecha de despacho')).toBeInTheDocument();
  });

  it('a batch never takes a shipment without a dispatch day; choosing it one by one prints it', async () => {
    api.get.mockResolvedValue({ data: ENVIOS_DESPACHO });
    api.post.mockResolvedValue({ data: { zpl: 'z', impresos: ['1', '2'], errores: [], carga_activa: false } });
    render(<TabEtiquetasML />);
    await elegirFlex();
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await confirmarFecha();
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/preparacion/etiquetas-ml/imprimir',
        expect.objectContaining({ shipment_ids: ['1', '2'], modo: 'lote' }),
      ),
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
    fireEvent.click(screen.getByLabelText('Seleccionar envío 3'));
    fireEvent.click(screen.getByRole('button', { name: /Imprimir seleccionadas \(1\)/ }));
    await confirmarFecha();
    await waitFor(() =>
      expect(api.post).toHaveBeenLastCalledWith(
        '/preparacion/etiquetas-ml/imprimir',
        expect.objectContaining({ shipment_ids: ['3'], modo: 'seleccion' }),
      ),
    );
  });

  it('a batch with only shipments without a dispatch day is off, and says why', async () => {
    api.get.mockResolvedValue({ data: [{ ...envio('3', 'chico', 'R1'), fecha_despacho: null }] });
    render(<TabEtiquetasML />);
    await elegirFlex();
    const boton = await screen.findByRole('button', { name: /Imprimir lote chico/ });
    expect(boton).toBeDisabled();
    expect(boton).toHaveAttribute('title', expect.stringMatching(/sin fecha de despacho/i));
  });
});
