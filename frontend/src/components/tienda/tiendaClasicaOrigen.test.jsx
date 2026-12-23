/** Tienda Precio Clásica: the badge of a price the automatic deletion rule set at a markup (clasica-auto-delete S7). */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

import { ClasicaCell } from './TiendaCells';
import TiendaTarjetas from './TiendaTarjetas';

const ORIGEN = { kind: 'average', markup: 23.5, price: 90000, since: '2026-12-21T12:00:00Z', reasons: ['paused'], average_sales_count: 8 };
const FILA = { item_id: 1, codigo: 'SKU-1', descripcion: 'Producto', stock: 0, precio_lista_ml: 90000, markup: 23.5 };

describe('Tienda Clásica origin badge', () => {
  it.each([
    ['normal cell', (p) => render(<ClasicaCell p={p} />).container],
    ['"Filas finas" cell', (p) => render(<ClasicaCell p={p} ctx={{ densa: true }} />).container],
    ['phone card', (p) => render(<TiendaTarjetas productos={[p]} ctx={{}} visibles={new Set(['precio_clasica'])} onAbrirFila={() => {}} />).container],
  ])('%s: badge for a rule price, nothing for a normal one', (_nombre, pintar) => {
    const marcada = pintar({ ...FILA, clasica_origin: ORIGEN });
    expect(marcada).toHaveTextContent('Prom.');
    expect(marcada).toHaveTextContent('90.000');
    const normal = pintar({ ...FILA, clasica_origin: null });
    expect(normal.querySelector('[data-clasica-origin]')).toBeNull();
    expect(screen.getAllByText(/Prom\./)).toHaveLength(1);
  });
});
