import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { buildTiendaColumns } from './tiendaColumns';
import TiendaTarjetas from './TiendaTarjetas';

const ctx = {
  productos: [],
  productosSeleccionados: new Set(),
  seleccionarTodos: vi.fn(),
  toggleSeleccion: vi.fn(),
  puedeVerWebTarjeta: false,
  vistaModoPrecioGremioUSD: false,
  navegacion: null,
  densa: false,
};

const stockColumn = () => buildTiendaColumns(ctx).find((column) => column.key === 'stock');

describe('Tienda new view — the stock column marks open purchase orders (D3d)', () => {
  it('shows the stock unchanged and a separate "+N en OC" chip', () => {
    render(<>{stockColumn().render({ item_id: 1, stock: 3, oc_pendiente: 1500 })}</>);
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('+1.500 en OC')).toHaveAttribute(
      'title',
      '1.500 unidades pendientes de ingresar por orden de compra abierta',
    );
  });

  it('shows only the stock without an open purchase order', () => {
    const { container } = render(<>{stockColumn().render({ item_id: 1, stock: 3, oc_pendiente: null })}</>);
    expect(container).toHaveTextContent(/^3$/);
  });
});

describe('Tienda phone cards — open purchase orders (D3d)', () => {
  const tarjetas = (producto) =>
    render(
      <TiendaTarjetas
        productos={[{ item_id: 1, codigo: 'SKU1', descripcion: 'Producto', stock: 0, ...producto }]}
        ctx={ctx}
        visibles={new Set()}
        onAbrirFila={vi.fn()}
      />,
    );

  it('shows the chip beside the stock', () => {
    tarjetas({ oc_pendiente: 12 });
    expect(screen.getByText('Stock 0')).toBeInTheDocument();
    expect(screen.getByText('+12 en OC')).toBeInTheDocument();
  });

  it('shows no chip without an open purchase order', () => {
    tarjetas({});
    expect(screen.queryByText(/en OC/)).not.toBeInTheDocument();
  });
});

describe('Tienda phone cards — open purchase orders (D3d)', () => {
  const tarjetas = (producto) =>
    render(
      <TiendaTarjetas
        productos={[{ item_id: 1, codigo: 'SKU1', descripcion: 'Producto', stock: 0, ...producto }]}
        ctx={ctx}
        visibles={new Set()}
        onAbrirFila={vi.fn()}
      />,
    );

  it('shows the chip beside the stock', () => {
    tarjetas({ oc_pendiente: 12 });
    expect(screen.getByText('Stock 0')).toBeInTheDocument();
    expect(screen.getByText('+12 en OC')).toBeInTheDocument();
  });

  it('shows no chip without an open purchase order', () => {
    tarjetas({});
    expect(screen.queryByText(/en OC/)).not.toBeInTheDocument();
  });
});
