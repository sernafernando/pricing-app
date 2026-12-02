import { describe, expect, it } from 'vitest';
import { alcanceDelContrato, alcanceDesdeDetalle, contadoresDelTope, previewTope } from './tacticalTiendas';

const GRUPOS = [
  { value: '57997', ids: ['57997'], label: 'GaussOnline' },
  { value: '2645,471846', ids: ['2645', '471846'], label: 'TP-Link' },
];

// Owner (2026-12-02): "ml, web, por fuera, y luego ml tiene el filtro de tienda dentro". `ml` in the keys is the
// Mercado Libre box; `todasTiendas` is "Todas las tiendas oficiales" inside it.
const TODO = ['ml', 'tienda_nube', 'fuera'];

describe('alcanceDelContrato', () => {
  it('expands a clave group of Mercado Libre and keeps the channels', () => {
    expect(alcanceDelContrato(false, ['ml', '2645,471846', 'fuera'], GRUPOS)).toEqual({
      todas_tiendas: false,
      tiendas: [
        { tipo: 'oficial', store_id: 2645 },
        { tipo: 'oficial', store_id: 471846 },
        { tipo: 'fuera', store_id: null },
      ],
    });
  });

  it('every store of Mercado Libre, Web and Por fuera is stored as all, with no row (S2)', () => {
    expect(alcanceDelContrato(true, TODO, GRUPOS)).toEqual({ todas_tiendas: true, tiendas: [] });
  });

  it('every store of Mercado Libre without Por fuera sends an ml row and Tienda Nube', () => {
    expect(alcanceDelContrato(true, ['ml', 'tienda_nube'], GRUPOS)).toEqual({
      todas_tiendas: false,
      tiendas: [
        { tipo: 'ml', store_id: null },
        { tipo: 'tienda_nube', store_id: null },
      ],
    });
  });

  it('without Mercado Libre its stores are not sent, only the channels', () => {
    expect(alcanceDelContrato(false, ['57997', 'fuera'], GRUPOS)).toEqual({
      todas_tiendas: false,
      tiendas: [{ tipo: 'fuera', store_id: null }],
    });
  });
});

describe('previewTope', () => {
  it('shows one row per target when caps are per store', () => {
    const preview = previewTope({
      todasTiendas: false,
      seleccionKeys: ['ml', '57997', '2645,471846'],
      grupos: GRUPOS,
      topeCompartido: false,
      ejemploTope: 100,
    });
    expect(preview.titulo).toBe('Un tope para cada tienda o canal');
    expect(preview.filas).toEqual([
      { label: 'GaussOnline', valor: '100 u.' },
      { label: 'TP-Link (2 tiendas)', valor: '100 u. cada una' },
    ]);
    expect(preview.ayuda).toBe(
      'Cada una cuenta sus ventas aparte: cuando una llega a 100 u. vendidas, deja de acreditar solo en esa y las demás siguen hasta sus propias 100 u.',
    );
  });

  it('with every store and per-store caps, says each store, the no-store sales and each channel get their own cap', () => {
    const preview = previewTope({
      todasTiendas: true,
      seleccionKeys: TODO,
      grupos: GRUPOS,
      topeCompartido: false,
      ejemploTope: 100,
    });
    expect(preview.filas).toEqual([
      { label: 'Cada tienda oficial (3)', valor: '100 u. cada una' },
      { label: 'Ventas sin tienda oficial', valor: '100 u.' },
      { label: 'Por fuera', valor: '100 u.' },
      { label: 'Tienda Nube', valor: '100 u.' },
    ]);
  });

  it('shows a shared pool when the toggle is on', () => {
    const preview = previewTope({
      todasTiendas: false,
      seleccionKeys: ['ml', '57997', 'fuera'],
      grupos: GRUPOS,
      topeCompartido: true,
      ejemploTope: 100,
    });
    expect(preview.titulo).toBe('Un solo tope entre todas');
    expect(preview.filas).toEqual([{ label: 'GaussOnline + Por fuera', valor: '100 u. en total' }]);
    expect(preview.ayuda).toBe(
      'Las ventas de todas suman al mismo tope: cuando se vendan 100 u. en total, deja de acreditar en todas.',
    );
  });

  it('formats the example cap as Argentina does', () => {
    const preview = previewTope({ todasTiendas: true, seleccionKeys: TODO, grupos: GRUPOS, topeCompartido: true, ejemploTope: 1500 });
    expect(preview.filas).toEqual([{ label: 'Todas las tiendas oficiales + Por fuera + Tienda Nube', valor: '1.500 u. en total' }]);
  });

  it('without a unit cap in the lines, speaks of the line cap', () => {
    const base = { todasTiendas: false, seleccionKeys: ['ml', '57997', '2645,471846'], grupos: GRUPOS, ejemploTope: null };
    const compartido = previewTope({ ...base, topeCompartido: true });
    expect(compartido.filas).toEqual([{ label: 'GaussOnline + TP-Link', valor: 'tope de la línea, en total' }]);
    expect(compartido.ayuda).toBe(
      'Las ventas de todas suman al mismo tope: cuando juntas llegan al tope de la línea, deja de acreditar en todas.',
    );
    const porTienda = previewTope({ ...base, topeCompartido: false });
    expect(porTienda.filas).toEqual([
      { label: 'GaussOnline', valor: 'tope de la línea' },
      { label: 'TP-Link (2 tiendas)', valor: 'tope de la línea, cada una' },
    ]);
    expect(porTienda.ayuda).toBe(
      'Cada una cuenta sus ventas aparte: cuando una llega al tope de la línea, deja de acreditar solo en esa y las demás siguen.',
    );
  });

  it('Mercado Libre ticked with no store shows in the cap box, never dropped', () => {
    const sinTienda = { todasTiendas: false, seleccionKeys: ['ml', 'tienda_nube'], grupos: GRUPOS };
    expect(previewTope({ ...sinTienda, topeCompartido: true }).filas).toEqual([
      { label: 'Mercado Libre (ninguna tienda elegida) + Tienda Nube', valor: 'tope de la línea, en total' },
    ]);
    expect(previewTope({ ...sinTienda, topeCompartido: false, ejemploTope: 100 }).filas).toEqual([
      { label: 'Mercado Libre (ninguna tienda elegida)', valor: 'elegí una tienda' },
      { label: 'Tienda Nube', valor: '100 u.' },
    ]);
  });

  it('with nothing chosen, keeps the title of the mode and asks for a store', () => {
    const preview = previewTope({ todasTiendas: false, seleccionKeys: [], grupos: GRUPOS, topeCompartido: false, ejemploTope: 100 });
    expect(preview).toEqual({
      modo: 'por_tienda',
      titulo: 'Un tope para cada tienda o canal',
      filas: [],
      ayuda: 'Elegí al menos una tienda o canal.',
      lineas: [],
    });
  });
});

// Owner: "solo pone en la leyenda la primer línea de abajo no todas" (tactical sell in USD S9).
describe('previewTope with several lines', () => {
  const lineas = [
    { label: 'Línea 1 · A-1', valor: '4 u.' },
    { label: 'Línea 2 · B-2', valor: '40 u.' },
  ];

  it('lists every line with its own cap and speaks of each line cap', () => {
    const preview = previewTope({
      todasTiendas: false,
      seleccionKeys: ['ml', '57997', 'fuera'],
      grupos: GRUPOS,
      topeCompartido: true,
      ejemploTope: 4,
      lineas,
    });
    expect(preview.lineas).toEqual(lineas);
    expect(preview.filas).toEqual([{ label: 'GaussOnline + Por fuera', valor: 'tope de cada línea, en total' }]);
    expect(preview.ayuda).toBe(
      'Cada línea tiene su propio tope. Las ventas de todas suman al mismo tope de esa línea: cuando juntas llegan a él, esa línea deja de acreditar en todas.',
    );
  });

  it('with one line keeps its cap in the rows and lists nothing more', () => {
    const preview = previewTope({ todasTiendas: true, seleccionKeys: TODO, grupos: GRUPOS, topeCompartido: true, ejemploTope: 4, lineas: lineas.slice(0, 1) });
    expect(preview.lineas).toEqual([]);
    expect(preview.filas).toEqual([{ label: 'Todas las tiendas oficiales + Por fuera + Tienda Nube', valor: '4 u. en total' }]);
  });
});

describe('contadoresDelTope', () => {
  const base = { grupos: GRUPOS, alcancePorTienda: true };

  it('counts one cap per official store and channel, as the engines split it', () => {
    expect(contadoresDelTope({ ...base, todasTiendas: false, seleccionKeys: ['ml', '2645,471846', 'fuera'], topeCompartido: false })).toBe(3);
    expect(contadoresDelTope({ ...base, todasTiendas: true, seleccionKeys: TODO, topeCompartido: false })).toBe(6);
  });

  it('with every store counts only the active ones, as the engines do', () => {
    expect(contadoresDelTope({ ...base, tiendasActivas: 2, todasTiendas: true, seleccionKeys: TODO, topeCompartido: false })).toBe(5);
    const preview = previewTope({ grupos: GRUPOS, tiendasActivas: 2, todasTiendas: true, seleccionKeys: TODO, topeCompartido: false, ejemploTope: 10 });
    expect(preview.filas[0]).toEqual({ label: 'Cada tienda oficial (2)', valor: '10 u. cada una' });
  });

  it('every store of Mercado Libre without the channels counts each store and the sales without one', () => {
    expect(contadoresDelTope({ ...base, tiendasActivas: 2, todasTiendas: true, seleccionKeys: ['ml'], topeCompartido: false })).toBe(3);
    const preview = previewTope({ grupos: GRUPOS, tiendasActivas: 2, todasTiendas: true, seleccionKeys: ['ml', 'tienda_nube'], topeCompartido: false, ejemploTope: 10 });
    expect(preview.filas).toEqual([
      { label: 'Cada tienda oficial (2)', valor: '10 u. cada una' },
      { label: 'Ventas sin tienda oficial', valor: '10 u.' },
      { label: 'Tienda Nube', valor: '10 u.' },
    ]);
  });

  it('without Mercado Libre counts only the channels', () => {
    expect(contadoresDelTope({ ...base, todasTiendas: true, seleccionKeys: ['fuera', 'tienda_nube'], topeCompartido: false })).toBe(2);
    const preview = previewTope({ grupos: GRUPOS, todasTiendas: true, seleccionKeys: ['fuera'], topeCompartido: true, ejemploTope: 5 });
    expect(preview.filas).toEqual([{ label: 'Por fuera', valor: '5 u. en total' }]);
  });

  it('is one with a shared cap, or while the store scope is off', () => {
    expect(contadoresDelTope({ ...base, todasTiendas: true, seleccionKeys: TODO, topeCompartido: true })).toBe(1);
    expect(contadoresDelTope({ ...base, alcancePorTienda: false, todasTiendas: true, seleccionKeys: TODO, topeCompartido: false })).toBe(1);
  });
});

describe('alcanceDesdeDetalle', () => {
  it('a tactical with every store shows every box ticked', () => {
    expect(alcanceDesdeDetalle({ todas_tiendas: true, tiendas: [] }, GRUPOS)).toEqual({ todasTiendas: true, tiendaKeys: TODO });
  });

  it('maps official store ids back to clave groups under Mercado Libre, and the channels', () => {
    const tactical = {
      todas_tiendas: false,
      tiendas: [
        { tipo: 'oficial', store_id: 2645 },
        { tipo: 'oficial', store_id: 471846 },
        { tipo: 'fuera', store_id: null },
      ],
    };
    expect(alcanceDesdeDetalle(tactical, GRUPOS)).toEqual({ todasTiendas: false, tiendaKeys: ['ml', '2645,471846', 'fuera'] });
  });

  it('an ml row is every store of Mercado Libre', () => {
    const tactical = { todas_tiendas: false, tiendas: [{ tipo: 'ml', store_id: null }, { tipo: 'tienda_nube', store_id: null }] };
    expect(alcanceDesdeDetalle(tactical, GRUPOS)).toEqual({ todasTiendas: true, tiendaKeys: ['ml', 'tienda_nube'] });
  });

  it('a tactical with only channels leaves Mercado Libre unticked', () => {
    const tactical = { todas_tiendas: false, tiendas: [{ tipo: 'tienda_nube', store_id: null }] };
    expect(alcanceDesdeDetalle(tactical, GRUPOS)).toEqual({ todasTiendas: true, tiendaKeys: ['tienda_nube'] });
  });

  it('editing changes nothing: what it reads back sends the same scope', () => {
    for (const tactical of [
      { todas_tiendas: true, tiendas: [] },
      { todas_tiendas: false, tiendas: [{ tipo: 'ml', store_id: null }, { tipo: 'fuera', store_id: null }] },
      { todas_tiendas: false, tiendas: [{ tipo: 'oficial', store_id: 57997 }, { tipo: 'tienda_nube', store_id: null }] },
      { todas_tiendas: false, tiendas: [{ tipo: 'fuera', store_id: null }] },
    ]) {
      const { todasTiendas, tiendaKeys } = alcanceDesdeDetalle(tactical, GRUPOS);
      expect(alcanceDelContrato(todasTiendas, tiendaKeys, GRUPOS)).toEqual({ todas_tiendas: tactical.todas_tiendas, tiendas: tactical.tiendas });
    }
  });

  it('keeps a saved store its group no longer covers, on its own, instead of dropping it', () => {
    const tactical = { todas_tiendas: false, tiendas: [{ tipo: 'oficial', store_id: 2645 }, { tipo: 'oficial', store_id: 999 }] };
    const { todasTiendas, tiendaKeys } = alcanceDesdeDetalle(tactical, GRUPOS);

    expect(tiendaKeys).toEqual(['ml', '2645', '999']);
    expect(alcanceDelContrato(todasTiendas, tiendaKeys, GRUPOS).tiendas).toEqual(tactical.tiendas);
  });

  it('keeps every saved store when the store list failed to load', () => {
    const tactical = { todas_tiendas: false, tiendas: [{ tipo: 'oficial', store_id: 57997 }, { tipo: 'tienda_nube', store_id: null }] };

    expect(alcanceDesdeDetalle(tactical, []).tiendaKeys).toEqual(['ml', '57997', 'tienda_nube']);
  });

  it('does not pick a group with no stores', () => {
    const tactical = { todas_tiendas: false, tiendas: [{ tipo: 'oficial', store_id: 57997 }] };

    expect(alcanceDesdeDetalle(tactical, [{ value: 'vacio', ids: [], label: 'Vacío' }, ...GRUPOS]).tiendaKeys).toEqual(['ml', '57997']);
  });
});
