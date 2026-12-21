/**
 * Owner 17/12: "Agregar las promos y sacar rebate a la columna clásica de tienda. Centrar el stock en la columna".
 * Precio Clásica shows the best ML promo the row already carries (`mejor_oferta_*`, the same fields as Productos'
 * Mejor Oferta) instead of the Rebate block, in every view (normal, "Filas finas" and the phone card), and the Stock
 * column is centered in the new table.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

import { ClasicaCell } from './TiendaCells';
import TiendaTarjetas from './TiendaTarjetas';
import { buildTiendaColumns } from './tiendaColumns';

const FILA = {
  item_id: 1,
  codigo: 'SKU-UNO',
  descripcion: 'Producto uno',
  stock: 5,
  precio_lista_ml: 90000,
  markup: 10,
  participa_rebate: true,
  precio_rebate: 85000,
  markup_rebate: 4,
  out_of_cards: true,
  mejor_oferta_precio: 80000,
  mejor_oferta_markup: 0.152,
  mejor_oferta_porcentaje_rebate: 5,
  mejor_oferta_monto_rebate: 4000,
  mejor_oferta_fecha_hasta: '2026-12-31',
  mejor_oferta_pvp_seller: 76000,
  sell_in_out: {
    sell_in: null,
    sell_out: { rebate: { monto_unit: 500, campana_ids: [3] } },
    markups_sell_in: {},
    markups_sell_in_out: { rebate: 6 },
  },
};

const SIN_PROMO = { ...FILA, mejor_oferta_precio: null, mejor_oferta_markup: null };

describe('Tienda Precio Clásica: promos in, rebate out', () => {
  it('shows the best promo with its markup and details, and no Rebate block', () => {
    const { container } = render(<ClasicaCell p={FILA} />);

    const promo = container.querySelector('.clasica-promo-resumen');
    expect(promo).not.toBeNull();
    expect(within(promo).getByText('Promo')).toBeInTheDocument();
    expect(within(promo).getByText('$80.000')).toBeInTheDocument();
    expect(within(promo).getByText('15.20%')).toBeInTheDocument();
    expect(promo).toHaveTextContent('Hasta 31/12');
    expect(promo).toHaveTextContent('PVP $ 76.000');
    expect(container).not.toHaveTextContent(/Rebate|Out of Cards|En cards|85\.000/);
    expect(container).not.toHaveTextContent('c/ SO: 6,00 %');
    expect(container.querySelector('.clasica-rebate-resumen')).toBeNull();
  });

  it('shows no promo block when the row has no promo', () => {
    const { container } = render(<ClasicaCell p={SIN_PROMO} />);

    expect(container.querySelector('.clasica-promo-resumen')).toBeNull();
    expect(container).toHaveTextContent('$90.000');
  });

  it('"Filas finas" keeps one line and moves the promo, not the rebate, to the tooltip', () => {
    const { container } = render(<ClasicaCell p={FILA} ctx={{ densa: true }} />);

    const celda = container.querySelector('.tienda-celda-fina');
    expect(celda.getAttribute('title')).toContain('Promo: $80.000 · 15.20%');
    expect(celda.getAttribute('title')).toContain('Hasta 31/12');
    expect(celda.getAttribute('title')).not.toMatch(/Rebate: \$|Out of Cards|En cards/);
    expect(container).not.toHaveTextContent(/Reb /);
  });

  it('the phone card shows the promo under Clásica, never the rebate sell out', () => {
    render(
      <TiendaTarjetas productos={[FILA]} ctx={{}} visibles={new Set(['precio_clasica'])} onAbrirFila={() => {}} />,
    );

    const clasica = screen.getByText('Clásica').closest('[data-precio]');
    expect(within(clasica).getByText('Promo $80.000 · 15.20%')).toBeInTheDocument();
    expect(clasica).not.toHaveTextContent(/Reb /);
  });

  it('the phone card shows no promo line without a promo', () => {
    render(
      <TiendaTarjetas productos={[SIN_PROMO]} ctx={{}} visibles={new Set(['precio_clasica'])} onAbrirFila={() => {}} />,
    );

    expect(screen.getByText('Clásica').closest('[data-precio]')).not.toHaveTextContent('Promo');
  });
});

describe('Tienda Stock column', () => {
  it('is centered in the new table', () => {
    const cols = buildTiendaColumns({ productos: [], productosSeleccionados: new Set(), puedeVerCostos: true });
    expect(cols.find((c) => c.key === 'stock').align).toBe('center');
  });
});
