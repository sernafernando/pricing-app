/**
 * The chosen mensajería does not reach every zone (owner, 28/12: ELITE without Cañuelas): those shipments are not
 * printed with it, and the screen says how many and which. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor, act } from '@testing-library/react';
import TabEtiquetasML from './TabEtiquetasML';
import api from '../services/api';
import { listarImpresoras, printZpl } from '../services/zebraPrint';
import { mlPublicationsPresetsAPI } from '../services/mlPublicationsPresets';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../services/zebraPrint', () => ({
  printZpl: vi.fn(),
  descargarZpl: vi.fn(),
  listarImpresoras: vi.fn(),
  guardarImpresora: vi.fn(),
  impresoraGuardada: vi.fn(() => null),
}));
vi.mock('../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: { list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
}));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

const envio = (id, extra = {}) => ({
  shipment_id: id,
  fecha_despacho: '2026-12-28',
  tipo: 'flex',
  domicilio: 'particular',
  zona: 'cordon_3',
  impreso: false,
  fuera_de_zona: null,
  productos: [{ codigo: 'R1', descripcion: 'Router', cantidad: 1 }],
  unidades: 1,
  grupo: 'R1',
  tamano: 'chico',
  ...extra,
});

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url, { params } = {}) => {
    if (url === '/logisticas') return { data: [{ id: 7, nombre: 'Elite Demo', activa: true }] };
    if (url.endsWith('/proximo-dia')) return { data: { fecha: '2026-12-29', para_imprimir: 0, impresas: 0, sin_habilitar: 0 } };
    return { data: [envio('1'), envio('2', { fuera_de_zona: params.logistica_id ? 'Cañuelas (CP 1814)' : null })] };
  });
  api.post.mockResolvedValue({ data: { zpl: 'Z', impresos: ['1'], errores: [], carga_activa: false } });
  printZpl.mockResolvedValue({ method: 'zebra', success: true });
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
  mlPublicationsPresetsAPI.list.mockResolvedValue([]);
});

const elegir = async (valor) => {
  await screen.findByRole('option', { name: 'Elite Demo' });
  fireEvent.change(screen.getByLabelText('Mensajería del preset'), { target: { value: valor } });
};

describe('Etiquetas ML: zones the mensajería does not do', () => {
  it('leaves them out of the batch, says how many and shows which', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    await elegir('7');
    const aviso = await screen.findByRole('region', { name: 'Zonas que Elite Demo no hace' });
    expect(within(aviso).getByRole('status')).toHaveTextContent('1 envío de zonas que Elite Demo no hace.');
    fireEvent.click(within(aviso).getByRole('button', { name: 'Ver cuáles' }));
    expect(within(aviso).getByText('2')).toBeInTheDocument();
    expect(within(aviso).getByText('Cañuelas (CP 1814)')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Imprimir lote chico' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Imprimir' }));
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0]).toEqual([
      '/preparacion/etiquetas-ml/imprimir',
      expect.objectContaining({ shipment_ids: ['1'], logistica_id: 7 }),
    ]);
  });

  it('"Asignar igual" puts them back in the list, marked, and tells the server which ones were accepted', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await screen.findByRole('button', { name: 'Flex' }));
    await elegir('7');
    fireEvent.click(await screen.findByRole('button', { name: 'Asignar igual' }));
    expect(screen.queryByRole('region', { name: /Zonas que/ })).not.toBeInTheDocument();
    expect(screen.getByText('· 2 envíos · 2 u.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Ver envíos de R1/ }));
    expect(screen.getByText('Elite Demo no hace Cañuelas (CP 1814)')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Imprimir lote chico' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Imprimir' }));
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1]).toMatchObject({ shipment_ids: ['1', '2'], logistica_id: 7, asignar_igual: ['2'] });
  });

  it('what was accepted for one mensajería is asked again for another', async () => {
    api.get.mockImplementation(async (url, { params } = {}) => {
      if (url === '/logisticas') {
        return { data: [{ id: 7, nombre: 'Elite Demo', activa: true }, { id: 8, nombre: 'Otra Demo', activa: true }] };
      }
      if (url.endsWith('/proximo-dia')) return { data: null };
      return { data: [envio('1'), envio('2', { fuera_de_zona: params.logistica_id ? 'Cañuelas (CP 1814)' : null })] };
    });
    render(<TabEtiquetasML />);
    await elegir('7');
    fireEvent.click(await screen.findByRole('button', { name: 'Asignar igual' }));
    await elegir('8');
    expect(await screen.findByRole('region', { name: 'Zonas que Otra Demo no hace' })).toBeInTheDocument();
  });

  it('while the list of the other mensajería loads, nothing of the previous one can be accepted for it', async () => {
    let soltar;
    api.get.mockImplementation(async (url, { params } = {}) => {
      if (url === '/logisticas') {
        return { data: [{ id: 7, nombre: 'Elite Demo', activa: true }, { id: 8, nombre: 'Otra Demo', activa: true }] };
      }
      if (url.endsWith('/proximo-dia')) return { data: null };
      const data = [envio('1'), envio('2', { fuera_de_zona: params.logistica_id ? 'Cañuelas (CP 1814)' : null })];
      return params.logistica_id === 8 ? new Promise((resolve) => (soltar = () => resolve({ data }))) : { data };
    });
    render(<TabEtiquetasML />);
    await elegir('7');
    await screen.findByRole('region', { name: 'Zonas que Elite Demo no hace' });
    await elegir('8');
    await waitFor(() => expect(soltar).toBeDefined());
    expect(screen.queryByRole('button', { name: 'Asignar igual' })).not.toBeInTheDocument();
    expect(screen.queryByText('· 2 envíos · 2 u.')).not.toBeInTheDocument();
    await act(async () => soltar());
    expect(await screen.findByRole('region', { name: 'Zonas que Otra Demo no hace' })).toBeInTheDocument();
  });

  it('without a mensajería every one can be printed', async () => {
    render(<TabEtiquetasML />);
    await elegir('7');
    await screen.findByRole('region', { name: 'Zonas que Elite Demo no hace' });
    await elegir('');
    await waitFor(() => expect(screen.queryByRole('region', { name: /Zonas que/ })).not.toBeInTheDocument());
    expect(screen.getByText('· 2 envíos · 2 u.')).toBeInTheDocument();
  });
});
