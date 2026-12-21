import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import ModalInfoProducto from './ModalInfoProducto';
import api from '../services/api';

// The MercadoLibre tab's per-publication status reads `ml_items.status` (the
// owner's source of truth, served as `publication_status`) with the shared
// Publicaciones ML labels — same chip as the promotions tree.

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));

const permisos = { pricing: false };
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    tienePermiso: (permiso) => permiso === 'productos.ver_info_mercadolibre' || (permiso === 'productos.ver_info_pricing' && permisos.pricing),
  }),
}));

function publicacion(mla, publication_status, publication_sub_status) {
  return { mla, lista_nombre: 'Clásica', publication_status, publication_sub_status };
}

describe('ModalInfoProducto - publication status from ml_items', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue({
      data: {
        publicaciones_ml: [
          publicacion('MLA_A', 'active', []),
          publicacion('MLA_P', 'paused', ['paused_by_seller']),
          publicacion('MLA_I', 'inactive', null),
          publicacion('MLA_N', 'no_ml_data', null),
          publicacion('MLA_X', undefined, undefined),
        ],
      },
    });
  });

  it('labels each publication with the shared Publicaciones ML status labels', async () => {
    render(<ModalInfoProducto isOpen onClose={() => {}} itemId={1} />);

    expect(await screen.findByText('Activa')).toBeInTheDocument();
    expect(screen.getByText('Pausada')).toHaveAttribute('title', 'paused_by_seller');
    expect(screen.getByText('Inactiva')).toBeInTheDocument();
    expect(screen.getByText('Sin datos de ML')).toBeInTheDocument();
  });
});

describe('ModalInfoProducto - Clásica origin badge (clasica-auto-delete S7)', () => {
  const detalle = (clasica_origin) => ({
    data: {
      producto: { item_id: 1, moneda_costo: 'USD', tipo_cambio_usado: 1000, iva: 21, costo_envio: 0 },
      pricing: { markup: 20, precio_lista_ml: 5000, clasica_origin },
      ultimas_compras: [],
      publicaciones_ml: [],
    },
  });

  beforeEach(() => {
    vi.clearAllMocks();
    permisos.pricing = true;
  });

  it('shows the badge next to the price of a rule price', async () => {
    api.get.mockResolvedValue(detalle({ kind: 'safety', markup: 20, price: 5000, since: '2026-12-21T12:00:00Z', reasons: ['paused'], average_sales_count: null }));
    render(<ModalInfoProducto isOpen onClose={() => {}} itemId={1} />);
    expect(await screen.findByText('Seg.')).toHaveAttribute('data-clasica-origin', 'safety');
  });

  it('shows nothing for a normal price', async () => {
    api.get.mockResolvedValue(detalle(null));
    render(<ModalInfoProducto isOpen onClose={() => {}} itemId={1} />);
    await screen.findByText('Precio:');
    expect(document.querySelector('[data-clasica-origin]')).toBeNull();
  });
});
