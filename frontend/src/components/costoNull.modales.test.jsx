/**
 * A product the ERP has no cost for (`costo` null, and so `costo_ars` null) shows «—» in the product info modal and in
 * the pricing modal, never 0 or "$undefined", and the info modal no longer crashes (owner rule: an unknown cost stays
 * unknown).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import ModalInfoProducto from './ModalInfoProducto';
import PricingModal from './PricingModal';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

vi.mock('../contexts/PermisosContext', () => ({
  // The list cost is shown only with `productos.ver_costos` (ModalInfoProducto.costo.test.jsx).
  usePermisos: () => ({
    tienePermiso: (permiso) => permiso === 'productos.ver_info_pricing' || permiso === 'productos.ver_costos',
  }),
}));

const producto = (moneda, costo, costoArs) => ({
  item_id: 1,
  codigo: 'SIN-COSTO',
  descripcion: 'Producto sin costo',
  marca: 'Marca',
  categoria: 'Categoria',
  stock: 2,
  moneda_costo: moneda,
  costo,
  tipo_cambio_usado: 1000,
  costo_ars: costoArs,
  iva: 21,
  costo_envio: 0,
  costo_si: null,
});

const valorDe = async (label) => (await screen.findByText(label)).nextElementSibling;

describe('ModalInfoProducto - unknown cost', () => {
  beforeEach(() => vi.clearAllMocks());

  it.each(['USD', 'ARS'])('shows «—» for a %s product without a cost', async (moneda) => {
    api.get.mockResolvedValue({
      data: { producto: producto(moneda, null, null), pricing: { markup: 20 }, ultimas_compras: [], publicaciones_ml: [] },
    });
    render(<ModalInfoProducto isOpen onClose={() => {}} itemId={1} />);

    expect(await valorDe(`Costo (${moneda}):`)).toHaveTextContent(/^—$/);
    if (moneda === 'USD') expect(await valorDe('Costo ARS:')).toHaveTextContent(/^—$/);
  });

  it('keeps a known cost as before', async () => {
    api.get.mockResolvedValue({
      data: { producto: producto('USD', 30, 30000), pricing: { markup: 20 }, ultimas_compras: [], publicaciones_ml: [] },
    });
    render(<ModalInfoProducto isOpen onClose={() => {}} itemId={1} />);

    expect(await valorDe('Costo (USD):')).toHaveTextContent('$30,00');
    expect(await valorDe('Costo ARS:')).toHaveTextContent('$30.000,00');
  });
});

describe('PricingModal - unknown cost', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue({ data: { con_oferta: 0, total_publicaciones: 0, publicaciones: [] } });
  });

  it.each(['USD', 'ARS'])('shows «—» for a %s product without a cost', (moneda) => {
    render(<PricingModal producto={producto(moneda, null, null)} onClose={() => {}} onSave={() => {}} />);

    expect(screen.getByText(/^Costo:/)).toHaveTextContent(`Costo: ${moneda} —`);
    expect(screen.getByText(/^Costo:/).textContent).not.toMatch(/undefined/);
  });

  it('keeps a known cost as before', () => {
    render(<PricingModal producto={producto('USD', 30, 30000)} onClose={() => {}} onSave={() => {}} />);

    expect(screen.getByText(/^Costo:/)).toHaveTextContent('Costo: USD $30.00');
  });
});
