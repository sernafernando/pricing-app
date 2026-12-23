import { describe, it, expect, vi } from 'vitest';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

import { buildTiendaColumns } from './tiendaColumns';

// The list cost is not costo SI: without `productos.ver_costos` the endpoint ignores sorting by it, so its header in
// the new table is not sortable (a click that does nothing reads as a bug). Costo SI stays sortable for everyone.
const columnas = (puedeVerCostos) =>
  buildTiendaColumns({ productos: [], productosSeleccionados: new Set(), puedeVerCostos });
const ordenable = (cols, key) => cols.find((c) => c.key === key).sortable;

describe('Tienda new table: Costo header sort', () => {
  it('is not sortable without productos.ver_costos, and Costo SI still is', () => {
    const cols = columnas(false);
    expect(ordenable(cols, 'costo')).toBe(false);
    expect(ordenable(cols, 'costo_si')).toBe(true);
  });

  it('is sortable with productos.ver_costos', () => {
    expect(ordenable(columnas(true), 'costo')).toBe(true);
  });
});
