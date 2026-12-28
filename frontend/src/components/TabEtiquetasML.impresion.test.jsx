/**
 * Preparación → Etiquetas ML: printing needs one tipo de envío, and a printed label never prints again by accident
 * (etiquetas-preset-log-duplicada S4, S2). Owner, verbatim: "el botón todos puede servirte para ver pero no para
 * imprimir, para imprimir seleccionas sí o sí un lado". Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import TabEtiquetasML from './TabEtiquetasML';
import api from '../services/api';
import { listarImpresoras, printZpl } from '../services/zebraPrint';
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

const MOTIVO_TIPO = 'Elegí Flex, Turbo o Colecta para imprimir';

// Due today: the API lists only what ML expects dispatched by today (a batch skips the ones without that day).
const hoy = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const envio = (shipment_id, grupo, impreso = false) => ({
  shipment_id,
  fecha_despacho: hoy(),
  tipo: 'flex',
  domicilio: 'particular',
  zona: 'caba',
  impreso,
  productos: [{ codigo: grupo, descripcion: `Prod ${grupo}`, cantidad: 1 }],
  unidades: 1,
  grupo,
  tamano: 'chico',
});
const ENVIOS = [envio('1', 'R1'), { ...envio('2', 'R1', true), fecha_envio_original: '2026-12-15' }, envio('3', 'R1')];
const PRESET = {
  id: 7,
  vista: 'etiquetas_ml',
  nombre: 'Flex chicos',
  compartido: true,
  editable: false,
  payload: { columns: { visibility: {}, order: [] }, params: { tipo: 'flex', tamano: 'chico' } },
};

const diaLocal = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
// ModalTesla has no dialog role: its box, found by its title.
const modal = async (titulo) => (await screen.findByRole('heading', { name: titulo })).closest('.modal-tesla');
const llamadasImprimir = () => api.post.mock.calls.filter(([url]) => url === '/preparacion/etiquetas-ml/imprimir');

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url) => ({ data: url === '/logisticas' ? [] : ENVIOS }));
  api.post.mockResolvedValue({
    data: { zpl: 'ZPL', impresos: ['1'], errores: [], ya_impresos: [], carga_activa: false, impresion_id: 1 },
  });
  printZpl.mockResolvedValue({ method: 'zebra', success: true });
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
  mlPublicationsPresetsAPI.list.mockResolvedValue([PRESET]);
});

async function abrirR1() {
  fireEvent.click(await screen.findByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
}

async function imprimirConHoy() {
  fireEvent.click(await screen.findByRole('button', { name: 'Imprimir' }));
  await waitFor(() => expect(llamadasImprimir()).toHaveLength(1));
  return llamadasImprimir()[0][1];
}

describe('S4: "Todos" is for looking, not for printing', () => {
  it('with Todos every print action is off, with the reason', async () => {
    render(<TabEtiquetasML />);
    await abrirR1();
    fireEvent.click(screen.getByLabelText('Seleccionar envío 1'));
    const acciones = [
      screen.getByRole('button', { name: /Imprimir lote chico/ }),
      screen.getByRole('button', { name: /Imprimir producto/ }),
      screen.getByRole('button', { name: /Imprimir seleccionadas \(1\)/ }),
      screen.getByRole('button', { name: 'Imprimir envío 1' }),
      screen.getByRole('button', { name: 'Reimprimir envío 2' }),
    ];
    for (const boton of acciones) {
      expect(boton).toBeDisabled();
      expect(boton).toHaveAttribute('title', MOTIVO_TIPO);
    }
    // Looking still works: the shipments are listed.
    expect(screen.getByLabelText('Seleccionar envío 3')).toBeInTheDocument();
  });

  it('with one tipo they print, and the print says its tipo, its mode and the filters on screen', async () => {
    render(<TabEtiquetasML />);
    await screen.findByRole('region', { name: 'Chico' });
    fireEvent.click(screen.getByRole('button', { name: 'Flex' }));
    const lote = await screen.findByRole('button', { name: /Imprimir lote chico/ });
    await waitFor(() => expect(lote).toBeEnabled());
    expect(lote).not.toHaveAttribute('title');
    fireEvent.click(lote);
    expect(await imprimirConHoy()).toEqual({
      shipment_ids: ['1', '3'],
      fecha_envio: diaLocal(),
      tipo: 'flex',
      modo: 'lote',
      reimpresion: false,
      filtros: { incluir_impresos: false, tipo: 'flex' },
    });
  });

  it('a selection and a single shipment carry their own mode; an active preset goes in the filters', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: /^Preset:/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Aplicar Flex chicos' }));
    await abrirR1();
    fireEvent.click(screen.getByLabelText('Seleccionar envío 3'));
    fireEvent.click(screen.getByRole('button', { name: /Imprimir seleccionadas \(1\)/ }));
    const seleccion = await imprimirConHoy();
    expect(seleccion).toMatchObject({ shipment_ids: ['3'], tipo: 'flex', modo: 'seleccion', reimpresion: false });
    expect(seleccion.filtros).toEqual({
      incluir_impresos: false,
      tipo: 'flex',
      tamano: 'chico',
      preset_id: 7,
      preset: 'Flex chicos',
    });

    // The product stays open after the reload: clicking its arrow again would close it.
    fireEvent.click(await screen.findByRole('button', { name: 'Imprimir envío 1' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Imprimir' }));
    await waitFor(() => expect(llamadasImprimir()).toHaveLength(2));
    expect(llamadasImprimir()[1][1]).toMatchObject({ shipment_ids: ['1'], modo: 'individual', reimpresion: false });
  });

  it('the server refusing a print shows its reason', async () => {
    // The app's HTTPException handler answers {error: {code, message}}, not FastAPI's {detail}.
    api.post.mockRejectedValue({
      response: { status: 422, data: { error: { code: 'VALIDATION_ERROR', message: 'Elegí un solo tipo de envío para imprimir' } } },
    });
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Turbo' }));
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Imprimir' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Elegí un solo tipo de envío para imprimir');
  });
});

describe('S2: a printed label prints again only through Reimprimir', () => {
  it('batch, product and selection leave out the printed ones, also when a printed one is picked to download it', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    await abrirR1();
    fireEvent.click(screen.getByLabelText('Seleccionar envío 2'));
    expect(screen.getByRole('button', { name: 'Imprimir seleccionadas (0)' })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Imprimir lote chico/ })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Imprimir envío 2' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Imprimir producto/ }));
    expect((await imprimirConHoy()).shipment_ids).toEqual(['1', '3']);
  });

  it('a batch with every label printed is off, with the reason', async () => {
    api.get.mockImplementation(async (url) => ({ data: url === '/logisticas' ? [] : [envio('2', 'R1', true)] }));
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    const lote = await screen.findByRole('button', { name: /Imprimir lote chico/ });
    await waitFor(() => expect(lote).toHaveAttribute('title', 'Ya están todas impresas: para volver a imprimir una usá Reimprimir'));
    expect(lote).toBeDisabled();
  });

  it('Reimprimir asks first, with the original date; cancelling prints nothing', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    await abrirR1();
    const reimprimir = screen.getByRole('button', { name: 'Reimprimir envío 2' });
    await waitFor(() => expect(reimprimir).toBeEnabled());
    fireEvent.click(reimprimir);
    const dialogo = await modal('Reimprimir etiqueta');
    expect(dialogo).toHaveTextContent('El envío 2 ya se imprimió');
    expect(dialogo).toHaveTextContent('Se va a reimprimir con la fecha de su primera impresión: 15/12/2026');
    fireEvent.click(within(dialogo).getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('heading', { name: 'Reimprimir etiqueta' })).not.toBeInTheDocument();
    expect(screen.queryByText('¿Para cuándo?')).not.toBeInTheDocument();
    expect(llamadasImprimir()).toHaveLength(0);
  });

  it('confirming reprints right away, without "¿Para cuándo?" and without a date: the server keeps the first one', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    await abrirR1();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Reimprimir envío 2' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Reimprimir envío 2' }));
    fireEvent.click(within(await modal('Reimprimir etiqueta')).getByRole('button', { name: 'Reimprimir' }));
    await waitFor(() => expect(llamadasImprimir()).toHaveLength(1));
    expect(screen.queryByText('¿Para cuándo?')).not.toBeInTheDocument();
    const cuerpo = llamadasImprimir()[0][1];
    expect(cuerpo).toEqual({
      shipment_ids: ['2'],
      tipo: 'flex',
      modo: 'individual',
      reimpresion: true,
      filtros: { incluir_impresos: false, tipo: 'flex' },
    });
    expect(cuerpo).not.toHaveProperty('fecha_envio');
  });

  it('without an original date (printed, never loaded) the confirm says so and asks for the date', async () => {
    api.get.mockImplementation(async (url) => ({
      data: url === '/logisticas' ? [] : [envio('1', 'R1'), { ...envio('2', 'R1', true), fecha_envio_original: null }],
    }));
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    await abrirR1();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Reimprimir envío 2' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Reimprimir envío 2' }));
    const dialogo = await modal('Reimprimir etiqueta');
    expect(dialogo).toHaveTextContent('No tiene fecha de una primera impresión: elegí para cuándo.');
    expect(dialogo).not.toHaveTextContent('Se va a reimprimir con la fecha de su primera impresión');
    fireEvent.click(within(dialogo).getByRole('button', { name: 'Reimprimir' }));
    expect(await screen.findByText('¿Para cuándo?')).toBeInTheDocument();
    expect(llamadasImprimir()).toHaveLength(0);
    expect(await imprimirConHoy()).toEqual({
      shipment_ids: ['2'],
      fecha_envio: diaLocal(),
      tipo: 'flex',
      modo: 'individual',
      reimpresion: true,
      filtros: { incluir_impresos: false, tipo: 'flex' },
    });
  });

  it('says how many were already printed and were not printed again', async () => {
    const yaImpresa = 'Ya impresa: para volver a imprimirla usá Reimprimir';
    api.post.mockResolvedValue({
      data: {
        zpl: 'ZPL',
        impresos: ['1'],
        ya_impresos: ['3', '4'],
        errores: [
          { shipment_id: '3', error: yaImpresa },
          { shipment_id: '4', error: yaImpresa },
        ],
        carga_activa: false,
        impresion_id: 2,
      },
    });
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    await imprimirConHoy();
    const estado = await screen.findByRole('status');
    expect(estado).toHaveTextContent('2 ya estaban impresas: no se volvieron a imprimir');
    expect(estado).not.toHaveTextContent(`3: ${yaImpresa}`);
  });
});

describe('ML saturated: the server retries by itself, the user gets ONE retry for the leftovers', () => {
  it('prints the rest, says which failed and why, and one button retries exactly those', async () => {
    const saturado = 'ML está saturado (demasiados pedidos)';
    api.post.mockResolvedValueOnce({
      data: {
        zpl: 'ZPL',
        impresos: ['1'],
        ya_impresos: [],
        errores: [{ shipment_id: '3', error: saturado }],
        reintentar: ['3'],
        carga_activa: false,
        impresion_id: 3,
      },
    });
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    const primero = await imprimirConHoy();
    expect(printZpl).toHaveBeenCalledTimes(1);
    const estado = await screen.findByRole('status');
    expect(estado).toHaveTextContent(`3: ${saturado}`);

    fireEvent.click(within(estado).getByRole('button', { name: 'Reintentar las que fallaron (1)' }));
    await waitFor(() => expect(llamadasImprimir()).toHaveLength(2));
    expect(llamadasImprimir()[1][1]).toEqual({ ...primero, shipment_ids: ['3'] });
    // The retry printed everything: no button is left.
    await waitFor(() => expect(screen.queryByRole('button', { name: /Reintentar las que fallaron/ })).toBeNull());
  });
});

describe('the retry button belongs to the print notice', () => {
  it('goes away when reloading the list fails afterwards', async () => {
    api.post.mockResolvedValueOnce({
      data: {
        zpl: 'ZPL',
        impresos: ['1'],
        ya_impresos: [],
        errores: [{ shipment_id: '3', error: 'ML está saturado (demasiados pedidos)' }],
        reintentar: ['3'],
        carga_activa: false,
        impresion_id: 4,
      },
    });
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    fireEvent.click(await screen.findByRole('button', { name: /Imprimir lote chico/ }));
    api.get.mockRejectedValue(new Error('caída'));
    await imprimirConHoy();
    expect(await screen.findByRole('status')).toHaveTextContent('No se pudo cargar la lista');
    expect(screen.queryByRole('button', { name: /Reintentar las que fallaron/ })).toBeNull();
  });
});
