/**
 * Preparación → Etiquetas ML: the kept copy of each printed label. Download it, for one and for several, find a parcel
 * that is already with the mensajería by its number, and reprint it from the copy. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import TabEtiquetasML from './TabEtiquetasML';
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
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));

const envio = (shipment_id, extra = {}) => ({
  shipment_id,
  fecha_despacho: '2026-12-26',
  fecha_envio_original: '2026-12-26',
  tipo: 'flex',
  domicilio: 'particular',
  zona: 'caba',
  impreso: true,
  fuera: null,
  productos: [{ codigo: 'R1', descripcion: 'Prod R1', cantidad: 1 }],
  unidades: 1,
  grupo: 'R1',
  tamano: 'chico',
  ...extra,
});
const COPIAS = '/preparacion/etiquetas-ml/copias';
const LISTA = '/preparacion/etiquetas-ml';
const despachado = envio('48000000001', { fuera: 'despachado' });

let copias;
let impresion;
beforeEach(() => {
  vi.clearAllMocks();
  copias = { zpl: 'COPIA', encontradas: ['1'], sin_copia: [] };
  impresion = { zpl: 'ZPL', impresos: ['48000000001'], errores: [], carga_activa: false, copias: ['48000000001'] };
  api.get.mockImplementation(async (url, { params } = {}) => {
    if (url === '/logisticas') return { data: [] };
    if (params.buscar) return { data: params.buscar.includes('48000000001') ? [despachado] : [] };
    return { data: [envio('1'), envio('2'), envio('3', { impreso: false })] };
  });
  api.post.mockImplementation(async (url) => ({ data: url === COPIAS ? copias : impresion }));
  printZpl.mockResolvedValue({ method: 'zebra', success: true });
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
  mlPublicationsPresetsAPI.list.mockResolvedValue([]);
});

const abrirR1 = async () => fireEvent.click(await screen.findByRole('button', { name: 'Ver envíos de R1 — Prod R1' }));
const buscar = async (texto) => {
  fireEvent.change(await screen.findByLabelText('Número de envío'), { target: { value: texto } });
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(LISTA, { params: { buscar: texto } }));
};

describe('Descargar the copy', () => {
  it('of one printed shipment, next to Reimprimir, whatever the tipo; one not printed has no button', async () => {
    render(<TabEtiquetasML />);
    await abrirR1();
    expect(screen.queryByRole('button', { name: 'Descargar etiqueta 3' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Descargar etiqueta 1' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Se descargó la copia de 1 etiqueta.');
    expect(api.post).toHaveBeenCalledWith(COPIAS, { shipment_ids: ['1'] });
    expect(descargarZpl).toHaveBeenCalledWith('COPIA', '1');
  });

  it('of the ticked ones in one file, only the printed ones, and says which have no copy', async () => {
    copias = { zpl: 'COPIA', encontradas: ['1'], sin_copia: ['2'] };
    render(<TabEtiquetasML />);
    await abrirR1();
    expect(screen.getByRole('button', { name: 'Descargar seleccionadas (0)' })).toBeDisabled();
    ['1', '2', '3'].forEach((id) => fireEvent.click(screen.getByLabelText(`Seleccionar envío ${id}`)));
    expect(screen.getByRole('button', { name: 'Imprimir seleccionadas (1)' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Descargar seleccionadas (2)' }));
    const aviso = await screen.findByRole('status');
    expect(aviso).toHaveTextContent('Se descargó la copia de 1 etiqueta.');
    expect(aviso).toHaveTextContent('Sin copia guardada: 2.');
    expect(api.post).toHaveBeenCalledWith(COPIAS, { shipment_ids: ['1', '2'] });
    expect(descargarZpl).toHaveBeenCalledWith('COPIA', 'copias-1');
  });

  it('leaves the cancelled ones out, says which, and still downloads the rest', async () => {
    copias = { zpl: 'COPIA', encontradas: ['1'], sin_copia: [], canceladas: ['2'], sin_confirmar: ['4'] };
    render(<TabEtiquetasML />);
    await abrirR1();
    ['1', '2'].forEach((id) => fireEvent.click(screen.getByLabelText(`Seleccionar envío ${id}`)));
    fireEvent.click(screen.getByRole('button', { name: 'Descargar seleccionadas (2)' }));
    const aviso = await screen.findByRole('status');
    expect(aviso).toHaveTextContent('Se descargó la copia de 1 etiqueta.');
    expect(aviso).toHaveTextContent('No se descargó, el envío está cancelado: 2.');
    expect(aviso).toHaveTextContent('No se descargó, no se pudo confirmar si el envío está cancelado: 4. Reintentá en unos minutos.');
    expect(descargarZpl).toHaveBeenCalledWith('COPIA', 'copias-1');
  });

  it('of a cancelled one downloads nothing', async () => {
    copias = { zpl: '', encontradas: [], sin_copia: [], canceladas: ['1'], sin_confirmar: [] };
    render(<TabEtiquetasML />);
    await abrirR1();
    fireEvent.click(screen.getByRole('button', { name: 'Descargar etiqueta 1' }));
    expect(await screen.findByRole('status')).toHaveTextContent('No se descargó, el envío está cancelado: 1.');
    expect(descargarZpl).not.toHaveBeenCalled();
  });

  it('keeps the button that prints again the ones that failed', async () => {
    impresion = {
      zpl: '', impresos: [], errores: [{ shipment_id: '3', error: 'ML caído' }], reintentar: ['3'], carga_activa: false, copias: [],
    };
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    await abrirR1();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Imprimir envío 3' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir envío 3' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Imprimir' }));
    await screen.findByRole('button', { name: /Reintentar las que fallaron \(1\)/ });
    fireEvent.click(await screen.findByRole('button', { name: 'Descargar etiqueta 1' }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Se descargó la copia'));
    expect(screen.getByRole('button', { name: /Reintentar las que fallaron \(1\)/ })).toBeInTheDocument();
  });

  it('without a copy says so and downloads nothing', async () => {
    copias = { zpl: '', encontradas: [], sin_copia: ['1'] };
    render(<TabEtiquetasML />);
    await abrirR1();
    fireEvent.click(screen.getByRole('button', { name: 'Descargar etiqueta 1' }));
    const aviso = await screen.findByRole('status');
    expect(aviso).toHaveTextContent('Sin copia guardada: 1. Se imprimió hace más días de los que se guardan, o no se imprimió desde acá.');
    expect(aviso).not.toHaveTextContent('Se descargó');
    expect(descargarZpl).not.toHaveBeenCalled();
  });
});

describe('a parcel already with the mensajería', () => {
  it('is found by its number and reprinted from the copy, and the screen says it is the copy', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    fireEvent.change(screen.getByLabelText('Número de envío'), { target: { value: '48000000001' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith(LISTA, { params: { buscar: '48000000001', tipo: 'flex' } }),
    );
    await waitFor(() => expect(screen.getByText('1 envíos · 1 u.')).toBeInTheDocument());
    await abrirR1();
    const fila = screen.getByLabelText('Seleccionar envío 48000000001').closest('li');
    expect(fila).toHaveTextContent('Ya despachado');
    expect(fila).not.toHaveTextContent('atrasado');
    fireEvent.click(within(fila).getByRole('button', { name: 'Reimprimir envío 48000000001' }));
    const dialogo = (await screen.findByRole('heading', { name: 'Reimprimir etiqueta' })).closest('.modal-tesla');
    expect(dialogo).toHaveTextContent('Ya se despachó: se imprime la copia guardada.');
    fireEvent.click(within(dialogo).getByRole('button', { name: 'Reimprimir' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Es la copia guardada.');
    expect(printZpl).toHaveBeenCalledWith('ZPL', 'reimpresion-48000000001', { reintentable: true });
  });

  it('that is not there says why', async () => {
    render(<TabEtiquetasML />);
    await buscar('49');
    expect(
      await screen.findByText('No encontramos ese envío: no hay que despacharlo hoy ni tiene una copia guardada.'),
    ).toBeInTheDocument();
  });
});
