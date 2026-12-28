/**
 * Preparación → Etiquetas ML → "Historial de impresiones" (etiquetas-preset-log-duplicada S3). Owner, verbatim:
 * "necesitamos un log de quién imprime, con que filtros imprime y que etiquetas imprime". Who printed, when, in which
 * mode, tipo, reprint or not, the filters and preset, how many; filtered by user and date; one opens to its labels.
 * Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import TabEtiquetasML from './TabEtiquetasML';
import api from '../services/api';
import { listarImpresoras } from '../services/zebraPrint';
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
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));

const LISTA = '/preparacion/etiquetas-ml/impresiones';
const IMPRESIONES = [
  {
    id: 12,
    usuario: { id: 3, nombre: 'Ana Demo' },
    created_at: '2026-12-15T13:40:00',
    modo: 'lote',
    reimpresion: false,
    tipo: 'flex',
    filtros: { tipo: 'flex', tamano: 'chico', zona: 'cordon_1', precio_max: '150000', preset_id: 7, preset: 'Moto sur' },
    fecha_envio: '2026-12-15',
    cantidad: 2,
    pedidos: 2,
  },
  {
    id: 11,
    usuario: { id: 4, nombre: 'Beto Demo' },
    created_at: '2026-12-15T11:05:00',
    modo: 'individual',
    reimpresion: true,
    tipo: 'colecta',
    filtros: { tipo: 'colecta', incluir_impresos: true, fecha_despacho: '2026-12-16' },
    fecha_envio: '2026-12-15',
    cantidad: 1,
    pedidos: 1,
  },
];
const DETALLE = {
  ...IMPRESIONES[0],
  envios: [
    { shipment_id: '40000000001', impreso: true, reimpresion: false },
    { shipment_id: '40000000002', impreso: false, reimpresion: false },
  ],
};

const diaLocal = (offset = 0) => {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
const pedidosHistorial = () => api.get.mock.calls.filter(([url]) => url === LISTA).map(([, c]) => c.params);

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url, config) => {
    if (url === LISTA) {
      const usuario = config?.params?.usuario_id;
      return { data: usuario ? IMPRESIONES.filter((i) => i.usuario.id === usuario) : IMPRESIONES };
    }
    if (url === `${LISTA}/12`) return { data: DETALLE };
    return { data: [] };
  });
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [] });
  mlPublicationsPresetsAPI.list.mockResolvedValue([]);
});

async function abrirHistorial() {
  render(<TabEtiquetasML />);
  fireEvent.click(await screen.findByRole('button', { name: 'Historial de impresiones' }));
  // ModalTesla has no dialog role: its box, found by its title.
  return (await screen.findByRole('heading', { name: 'Historial de impresiones' })).closest('.modal-tesla');
}

describe('S3: Historial de impresiones', () => {
  it('lists who printed, when, how, with which filters and preset, and how many, newest first', async () => {
    const historial = await abrirHistorial();
    await waitFor(() => expect(pedidosHistorial()).toEqual([{ desde: diaLocal(-6), hasta: diaLocal(), limit: 200 }]));
    const filas = await within(historial).findAllByRole('row');
    // The header, then one row per print.
    expect(filas).toHaveLength(3);
    const lote = filas[1];
    expect(lote).toHaveTextContent('Ana Demo');
    expect(lote).toHaveTextContent('15/12');
    expect(lote).toHaveTextContent('13:40');
    expect(lote).toHaveTextContent('Lote');
    expect(lote).toHaveTextContent('Flex');
    expect(lote).toHaveTextContent('No');
    expect(lote).toHaveTextContent('Preset: Moto sur');
    expect(lote).toHaveTextContent('Chico');
    expect(lote).toHaveTextContent('Cordón 1');
    expect(lote).toHaveTextContent('Precio máx. $ 150.000');
    expect(lote).toHaveTextContent('2');
    const reimpresion = filas[2];
    expect(reimpresion).toHaveTextContent('Beto Demo');
    expect(reimpresion).toHaveTextContent('Individual');
    expect(reimpresion).toHaveTextContent('Colecta');
    expect(reimpresion).toHaveTextContent('Sí');
    expect(reimpresion).toHaveTextContent('Incluye ya impresos');
    expect(reimpresion).toHaveTextContent('Despacho 16/12');
  });

  it('filters by user among the ones of the dates, and by dates', async () => {
    const historial = await abrirHistorial();
    const usuario = within(historial).getByLabelText('Usuario');
    await waitFor(() =>
      expect(within(usuario).getAllByRole('option').map((o) => o.textContent)).toEqual([
        'Todos los usuarios',
        'Ana Demo',
        'Beto Demo',
      ]),
    );
    fireEvent.change(usuario, { target: { value: '4' } });
    await waitFor(() =>
      expect(pedidosHistorial().at(-1)).toEqual({ desde: diaLocal(-6), hasta: diaLocal(), limit: 200, usuario_id: 4 }),
    );
    await waitFor(() => expect(within(historial).getAllByRole('row')).toHaveLength(2));
    // The other users stay offered while one is picked.
    expect(within(usuario).getAllByRole('option')).toHaveLength(3);

    fireEvent.change(within(historial).getByLabelText('Desde'), { target: { value: '2026-12-01' } });
    fireEvent.change(within(historial).getByLabelText('Hasta'), { target: { value: '2026-12-10' } });
    await waitFor(() =>
      expect(pedidosHistorial().at(-1)).toEqual({ desde: '2026-12-01', hasta: '2026-12-10', limit: 200, usuario_id: 4 }),
    );
  });

  it('opens one print to see its labels, printed or not, and goes back', async () => {
    const historial = await abrirHistorial();
    fireEvent.click(await within(historial).findByRole('button', { name: 'Ver etiquetas de la impresión 12' }));
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(`${LISTA}/12`));
    const etiquetas = await within(historial).findByRole('table', { name: 'Etiquetas de la impresión' });
    const filas = within(etiquetas).getAllByRole('row');
    expect(filas).toHaveLength(3);
    expect(filas[1]).toHaveTextContent('40000000001');
    expect(filas[1]).toHaveTextContent('Impresa');
    expect(filas[2]).toHaveTextContent('40000000002');
    expect(filas[2]).toHaveTextContent('No impresa');
    fireEvent.click(within(historial).getByRole('button', { name: 'Volver al historial' }));
    expect(await within(historial).findByRole('button', { name: 'Ver etiquetas de la impresión 11' })).toBeInTheDocument();
  });

  it('a failed load says so', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === LISTA) throw { response: { status: 500 } };
      return { data: [] };
    });
    const historial = await abrirHistorial();
    expect(await within(historial).findByRole('alert')).toHaveTextContent('No se pudo cargar el historial');
  });
});

describe('PDF de las etiquetas', () => {
  it('the history no longer shows nor asks for PDFs: they are generated from Envíos Flex', async () => {
    api.get.mockImplementation(async (url) => (url === LISTA ? { data: IMPRESIONES } : { data: [] }));
    const historial = await abrirHistorial();
    await within(historial).findAllByRole('row');
    expect(within(historial).queryByText('PDF comerciales')).not.toBeInTheDocument();
    expect(api.get.mock.calls.some(([url]) => url.includes('/pdfs'))).toBe(false);
  });
});
