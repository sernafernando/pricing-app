import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import ModalRma from './ModalRma';
import api from '../services/api';

// Owner 09/12: 'RMA tiene que ver los costos'. `GET /productos` blanks the ERP list cost without
// `productos.ver_costos`, so the RMA case modal searches products through the RMA-scoped
// `GET /rma-seguimiento/productos/buscar` (gated by `rma.ver`), which keeps the raw cost, and still prefills an item's
// price with `precio_lista_ml || costo`.

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (permiso) => permiso === 'rma.gestionar' }),
}));

const RESULTADOS = [
  {
    item_id: 9831, codigo: 'RMAB-1', descripcion: 'Mouse inalambrico', marca: 'MARCA', stock: 4,
    precio_lista_ml: 90000, costo: 12345, moneda_costo: 'USD',
  },
  {
    item_id: 9832, codigo: 'RMAB-2', descripcion: 'Mouse cableado', marca: 'MARCA', stock: 0,
    precio_lista_ml: null, costo: 12345, moneda_costo: 'USD',
  },
];

function mockApi() {
  api.get.mockImplementation((url) => {
    if (url === '/rma-seguimiento/opciones' || url === '/rma-seguimiento/depositos') {
      return Promise.resolve({ data: [] });
    }
    if (url === '/rma-seguimiento/productos/buscar') return Promise.resolve({ data: RESULTADOS });
    return Promise.reject(new Error(`not found: ${url}`));
  });
}

async function buscarProducto(texto) {
  render(<ModalRma caso={null} onClose={() => {}} />);
  const input = screen.getByPlaceholderText('Escribí un EAN, código o parte de la descripción...');
  fireEvent.change(input, { target: { value: texto } });
  await screen.findByText('Mouse inalambrico', {}, { timeout: 2000 });
}

const tarjetaArticulos = () => screen.getByText(/^Artículos \(1\)$/).closest('section') ?? document.body;

describe('ModalRma - product search through the RMA endpoint', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi();
  });

  it('searches through the RMA-scoped endpoint, never GET /productos', async () => {
    await buscarProducto('mouse');

    expect(api.get).toHaveBeenCalledWith('/rma-seguimiento/productos/buscar', {
      params: { search: 'mouse', limite: 10 },
    });
    expect(api.get.mock.calls.some(([url]) => url === '/productos')).toBe(false);
    // The results render as before: description, code, brand, stock and the ML list price.
    expect(screen.getByText('RMAB-1')).toBeInTheDocument();
    expect(screen.getByText('Stock: 4')).toBeInTheDocument();
    expect(screen.getByText('Sin stock')).toBeInTheDocument();
    expect(screen.getByText('$90.000')).toBeInTheDocument();
  });

  it('prefills the price with the ML list price', async () => {
    await buscarProducto('mouse');

    fireEvent.click(screen.getByText('Mouse inalambrico'));

    expect(within(tarjetaArticulos()).getByText('$90.000')).toBeInTheDocument();
  });

  it('prefills the price with the raw ERP cost when there is no ML list price', async () => {
    await buscarProducto('mouse');

    fireEvent.click(screen.getByText('Mouse cableado'));

    expect(within(tarjetaArticulos()).getByText('$12.345')).toBeInTheDocument();
  });
});
