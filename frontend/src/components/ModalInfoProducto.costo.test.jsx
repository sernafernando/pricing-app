import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import ModalInfoProducto from './ModalInfoProducto';
import api from '../services/api';

// The ERP list cost is not costo SI: `/productos/{id}/detalle` blanks it (`costo`, `costo_ars`) without
// `productos.ver_costos`, and the Costos section shows it hidden (***), never "$undefined", "NaN" or "0". Costo SI
// stays (owner 09/12: "los vendedores deben ver el costo SI").

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));

const permisos = { verCostos: false };
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (permiso) =>
      permiso === 'productos.ver_info_pricing' || (permiso === 'productos.ver_costos' && permisos.verCostos),
  }),
}));

const COSTO_SI = { costo: 25, moneda: 'USD', fuente: 'costo_si', costo_ars: 25000 };
const detalle = (producto) => ({
  data: {
    producto: { item_id: 1, moneda_costo: 'USD', tipo_cambio_usado: 1000, iva: 21, costo_envio: 0, costo_si: COSTO_SI, ...producto },
    pricing: { markup: 20 },
    ultimas_compras: [],
    publicaciones_ml: [],
  },
});

const valorDe = async (label) => (await screen.findByText(label)).nextElementSibling;

describe('ModalInfoProducto - list cost and productos.ver_costos', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    permisos.verCostos = false;
  });

  it('hides the list cost and its pesos as *** without the permission; costo SI stays', async () => {
    api.get.mockResolvedValue(detalle({ costo: null, costo_ars: null }));
    render(<ModalInfoProducto isOpen onClose={() => {}} itemId={1} />);

    expect(await valorDe('Costo (USD):')).toHaveTextContent(/^\*\*\*$/);
    expect(await valorDe('Costo ARS:')).toHaveTextContent(/^\*\*\*$/);
    expect(await valorDe('Costo SI:')).toHaveTextContent('USD 25,00');
    expect(document.body.textContent).not.toMatch(/undefined|NaN/);
  });

  it('shows the list cost and its pesos with the permission', async () => {
    permisos.verCostos = true;
    api.get.mockResolvedValue(detalle({ costo: 30, costo_ars: 30000 }));
    render(<ModalInfoProducto isOpen onClose={() => {}} itemId={1} />);

    expect(await valorDe('Costo (USD):')).toHaveTextContent('$30,00');
    expect(await valorDe('Costo ARS:')).toHaveTextContent('$30.000,00');
  });
});
