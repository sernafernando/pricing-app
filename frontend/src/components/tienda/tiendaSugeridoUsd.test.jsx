/**
 * Precio Sugerido in dollars (Daniela D3e): like Gremio, a toggle shows Sugerido in USD with the same dollar (the
 * page's `dolarVenta`) and the same format ("U$S 100,00"); without a dollar it stays in pesos. The panel always shows
 * the other currency too. Invented data.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

import { buildTiendaColumns } from './tiendaColumns';
import { SugeridoCell } from './SugeridoCell';
import TiendaTarjetas from './TiendaTarjetas';
import { PreciosTab } from './TiendaPanelTabs';

const PRODUCTO = {
  item_id: 1,
  codigo: 'SKU1',
  descripcion: 'Producto demo',
  stock: 4,
  precio_sugerido_sin_iva: 100000,
  precio_sugerido_con_iva: 121000,
  markup_sugerido_total: 25,
};

const ctxCon = (extra = {}) => ({
  productos: [],
  productosSeleccionados: new Set(),
  seleccionarTodos: vi.fn(),
  toggleSeleccion: vi.fn(),
  puedeVerWebTarjeta: false,
  vistaModoPrecioGremioUSD: false,
  vistaModoPrecioSugeridoUSD: true,
  dolarVenta: 1000,
  navegacion: null,
  densa: false,
  ...extra,
});

const columna = (ctx) => buildTiendaColumns(ctx).find((c) => c.key === 'precio_sugerido');

describe('Tienda: Precio Sugerido in USD (D3e)', () => {
  it('names the column by the currency it shows, like Gremio', () => {
    expect(columna(ctxCon()).header).toBe('Precio Sugerido USD');
    expect(columna(ctxCon({ vistaModoPrecioSugeridoUSD: false })).header).toBe('Precio Sugerido ARS');
  });

  it('shows the price without and with IVA in dollars, at the dollar Gremio uses', () => {
    render(<SugeridoCell p={PRODUCTO} ctx={ctxCon()} />);
    expect(screen.getByText('U$S 100,00')).toBeInTheDocument();
    expect(screen.getByText(/U\$S 121,00/)).toBeInTheDocument();
    expect(screen.getByText('25.0%')).toBeInTheDocument();
  });

  it('shows dollars in "Filas finas" too, with c/IVA in its detail', () => {
    render(<SugeridoCell p={PRODUCTO} ctx={ctxCon({ densa: true })} />);
    expect(screen.getByText('U$S 100,00')).toBeInTheDocument();
    expect(screen.getByTitle(/U\$S 121,00 c\/IVA/)).toBeInTheDocument();
  });

  it('stays in pesos when there is no dollar to convert with', () => {
    render(<SugeridoCell p={PRODUCTO} ctx={ctxCon({ dolarVenta: null })} />);
    expect(screen.getByText('$ 100.000,00')).toBeInTheDocument();
    expect(screen.queryByText(/U\$S/)).not.toBeInTheDocument();
  });

  it('without a dollar the column and the cards keep saying ARS, as their amounts are in pesos', () => {
    expect(columna(ctxCon({ dolarVenta: null })).header).toBe('Precio Sugerido ARS');
    render(
      <TiendaTarjetas
        productos={[PRODUCTO]}
        ctx={ctxCon({ dolarVenta: null })}
        visibles={new Set(['precio_sugerido'])}
        onAbrirFila={vi.fn()}
      />,
    );
    expect(screen.getByText('Sugerido')).toBeInTheDocument();
    expect(screen.queryByText('Sugerido USD')).not.toBeInTheDocument();
  });

  it('a missing price with IVA shows a dash, never U$S 0,00', () => {
    render(<SugeridoCell p={{ ...PRODUCTO, precio_sugerido_con_iva: null }} ctx={ctxCon()} />);
    expect(screen.getByText('U$S 100,00')).toBeInTheDocument();
    expect(screen.queryByText(/U\$S 0,00/)).not.toBeInTheDocument();
    expect(screen.getByText(/—/)).toBeInTheDocument();
  });

  it('stays in pesos with the toggle off', () => {
    render(<SugeridoCell p={PRODUCTO} ctx={ctxCon({ vistaModoPrecioSugeridoUSD: false })} />);
    expect(screen.getByText('$ 100.000,00')).toBeInTheDocument();
  });

  it('shows Sugerido USD on the phone cards', () => {
    render(<TiendaTarjetas productos={[PRODUCTO]} ctx={ctxCon()} visibles={new Set(['precio_sugerido'])} onAbrirFila={vi.fn()} />);
    expect(screen.getByText('Sugerido USD')).toBeInTheDocument();
    expect(screen.getByText('U$S 100,00')).toBeInTheDocument();
  });

  it('the panel shows Sugerido in the other currency as well', () => {
    render(<PreciosTab p={PRODUCTO} ctx={ctxCon()} puedeVerWebTarjeta={false} />);
    expect(screen.getByText('$ 100.000,00 sin IVA')).toBeInTheDocument();
  });
});
