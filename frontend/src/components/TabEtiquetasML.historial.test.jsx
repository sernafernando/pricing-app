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
    filtros: { tipo: 'colecta', incluir_impresos: true },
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

describe('PDF de las etiquetas Flex comerciales', () => {
  const PDFS = '/preparacion/etiquetas-ml/pdfs';
  const SUBIDA = {
    id: 'zip-1',
    estado: 'listo',
    cantidad: 3,
    faltantes: ['40000000009'],
    error: null,
    usuario: { id: 5, nombre: 'Caro Demo' },
    created_at: '2026-12-15T15:12:00',
    nombre_archivo: 'Etiqueta MercadoEnvios-202612151512.zip',
  };

  function conPdf(pdfs, subidas = []) {
    api.get.mockImplementation(async (url, config) => {
      if (url === LISTA) return { data: IMPRESIONES.map((i) => ({ ...i, pdf: pdfs[i.id] ?? null })) };
      if (url === PDFS) return { data: subidas };
      if (url.startsWith(`${PDFS}/`)) {
        expect(config).toEqual({ responseType: 'blob' });
        return {
          data: new Blob(['%PDF-1.6'], { type: 'application/pdf' }),
          headers: { 'content-disposition': 'attachment; filename="etiquetas-comerciales-20261215-1340.pdf"' },
        };
      }
      return { data: [] };
    });
  }

  beforeEach(() => {
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:pdf');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  it('shows each print\'s comercial PDF: download when stored, pending or failed otherwise, nothing without comerciales', async () => {
    conPdf({
      12: { id: 'p12', estado: 'listo', cantidad: 2, faltantes: [], error: null },
      11: { id: 'p11', estado: 'fallo', cantidad: 1, faltantes: [], error: 'Error del servidor de ML' },
    });
    const historial = await abrirHistorial();
    const descargar = await within(historial).findByRole('button', { name: 'Descargar PDF de comerciales de la impresión 12' });
    expect(descargar).toHaveTextContent('PDF (2)');
    const fallo = within(historial).getByText('PDF falló');
    expect(fallo).toHaveAttribute('title', 'Error del servidor de ML');

    const nombres = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function guardar() {
      nombres.push(this.download);
    });
    fireEvent.click(descargar);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith(`${PDFS}/p12/archivo`, { responseType: 'blob' }));
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
    // The name the server gives it: the print's date and time.
    await waitFor(() => expect(nombres).toEqual(['etiquetas-comerciales-20261215-1340.pdf']));
    click.mockRestore();
  });

  it('a pending PDF says so and a print without comerciales shows a dash', async () => {
    conPdf({ 12: { id: 'p12', estado: 'pendiente', cantidad: 2, faltantes: [], error: null } });
    const historial = await abrirHistorial();
    const filas = await within(historial).findAllByRole('row');
    expect(filas[1]).toHaveTextContent('PDF pendiente');
    expect(within(filas[2]).getByText('—')).toBeInTheDocument();
  });

  it('lists the ZIPs uploaded to Envíos Flex with their PDF and the labels ML did not return', async () => {
    conPdf({}, [SUBIDA]);
    const historial = await abrirHistorial();
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith(PDFS, { params: { desde: diaLocal(-6), hasta: diaLocal(), limit: 200 } }),
    );
    const zips = await within(historial).findByRole('table', { name: 'ZIP subidos' });
    const [, fila] = within(zips).getAllByRole('row');
    expect(fila).toHaveTextContent('Caro Demo');
    expect(fila).toHaveTextContent('Etiqueta MercadoEnvios-202612151512.zip');
    expect(within(fila).getByRole('button', { name: /Descargar PDF de comerciales del ZIP/ })).toHaveTextContent('PDF (3)');
    expect(within(fila).getByText('Faltan 1')).toHaveAttribute('title', 'ML no devolvió: 40000000009');
  });

  it('a failed download says so', async () => {
    conPdf({ 12: { id: 'p12', estado: 'listo', cantidad: 2, faltantes: [], error: null } });
    const base = api.get.getMockImplementation();
    api.get.mockImplementation(async (url, config) => {
      if (url === `${PDFS}/p12/archivo`) throw { response: { status: 409 } };
      return base(url, config);
    });
    const historial = await abrirHistorial();
    fireEvent.click(await within(historial).findByRole('button', { name: 'Descargar PDF de comerciales de la impresión 12' }));
    expect(await within(historial).findByRole('alert')).toHaveTextContent('No se pudo descargar el PDF');
  });

  it('the download error goes away when a download works or the dates change', async () => {
    conPdf({ 12: { id: 'p12', estado: 'listo', cantidad: 2, faltantes: [], error: null } });
    const base = api.get.getMockImplementation();
    let falla = true;
    api.get.mockImplementation(async (url, config) => {
      if (url === `${PDFS}/p12/archivo` && falla) throw { response: { status: 409 } };
      return base(url, config);
    });
    const historial = await abrirHistorial();
    const boton = await within(historial).findByRole('button', { name: 'Descargar PDF de comerciales de la impresión 12' });
    fireEvent.click(boton);
    expect(await within(historial).findByRole('alert')).toHaveTextContent('No se pudo descargar el PDF');
    falla = false;
    fireEvent.click(boton);
    await waitFor(() => expect(within(historial).queryByRole('alert')).not.toBeInTheDocument());

    falla = true;
    fireEvent.click(boton);
    expect(await within(historial).findByRole('alert')).toBeInTheDocument();
    fireEvent.change(within(historial).getByLabelText('Desde'), { target: { value: '2026-12-01' } });
    await waitFor(() => expect(within(historial).queryByRole('alert')).not.toBeInTheDocument());
  });
});
