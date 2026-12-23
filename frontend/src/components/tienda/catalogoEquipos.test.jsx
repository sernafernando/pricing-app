import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { columnasDeSpecs, filasDeEquipos, formatoSpec } from './catalogoEquipos';

const COLUMNAS = [
  { nombre: 'cpu_marca', grupo: 'Procesador', etiqueta: 'Marca', tipo: 'categorico', unidad: null },
  { nombre: 'ram_gb', grupo: 'Memoria', etiqueta: 'Capacidad', tipo: 'numerico', unidad: 'GB' },
  { nombre: 'pantalla_pulgadas', grupo: 'Pantalla', etiqueta: 'Tamaño', tipo: 'numerico', unidad: 'pulgadas' },
];

const miembro = (item_id, specs, coincide = true) => ({
  item_id, codigo: `C${item_id}`, descripcion: `NB ${item_id}`, marca: 'LENOVO', stock: 1, specs, coincide,
});

const GRUPOS = [
  {
    base: miembro(10, { cpu_marca: 'Intel', ram_gb: 8, pantalla_pulgadas: 15.6 }),
    variantes: [
      miembro(11, { cpu_marca: 'Intel', ram_gb: 16, pantalla_pulgadas: 15.6 }),
      miembro(12, { cpu_marca: 'Intel', ram_gb: 8, pantalla_pulgadas: 15.6 }, false),
    ],
  },
  { base: miembro(20, { cpu_marca: 'AMD', ram_gb: 8, pantalla_pulgadas: null }), variantes: [] },
];

// The Tienda rows of these products (prices etc.), keyed by item_id as the page's listing gives them.
const TIENDA = [10, 11, 12, 20].map((id) => ({ item_id: id, codigo: `C${id}`, precio_lista_ml: 1000 + id }));

describe('formatoSpec', () => {
  it('shows a number with its unit and an empty value as a dash', () => {
    expect(formatoSpec(COLUMNAS[1], 16)).toBe('16 GB');
    expect(formatoSpec(COLUMNAS[2], 15.6)).toBe('15.6"');
    expect(formatoSpec(COLUMNAS[0], 'Intel')).toBe('Intel');
    expect(formatoSpec(COLUMNAS[0], null)).toBe('—');
  });
});

describe('filasDeEquipos', () => {
  it('lists each base and, when its spoiler is open, its variants right under it', () => {
    const cerradas = filasDeEquipos(GRUPOS, TIENDA, new Set());
    const abiertas = filasDeEquipos(GRUPOS, TIENDA, new Set([10]));

    expect(cerradas.map((r) => r.item_id)).toEqual([10, 20]);
    expect(abiertas.map((r) => r.item_id)).toEqual([10, 11, 12, 20]);
    expect(abiertas[1].precio_lista_ml).toBe(1011); // the Tienda row, with its prices
    expect(abiertas[0]._equipo).toMatchObject({ esBase: true, variantes: 2, abierto: true });
    expect(abiertas[1]._equipo).toMatchObject({ esBase: false, baseId: 10 });
  });

  it('leaves out a product Tienda did not list', () => {
    const filas = filasDeEquipos(GRUPOS, TIENDA.filter((p) => p.item_id !== 11), new Set([10]));

    expect(filas.map((r) => r.item_id)).toEqual([10, 12, 20]);
  });
});

describe('columnasDeSpecs', () => {
  const celda = (columna, fila) => render(<div>{columna.render(fila)}</div>);

  it('is one column per spec, grouped by component', () => {
    const columnas = columnasDeSpecs(COLUMNAS);

    expect(columnas.map((c) => [c.key, c.group, c.header])).toEqual([
      ['spec_cpu_marca', 'Procesador', 'Marca'],
      ['spec_ram_gb', 'Memoria', 'Capacidad'],
      ['spec_pantalla_pulgadas', 'Pantalla', 'Tamaño'],
    ]);
  });

  it('marks a variant cell that differs from its base and dims the one that repeats it', () => {
    const [cpu, ram] = columnasDeSpecs(COLUMNAS);
    const filas = filasDeEquipos(GRUPOS, TIENDA, new Set([10]));
    const variante = filas.find((r) => r.item_id === 11);

    celda(ram, variante);
    expect(screen.getByText('16 GB')).toHaveAttribute('data-diff', 'distinto');
    celda(cpu, variante);
    expect(screen.getAllByText('Intel').at(-1)).toHaveAttribute('data-diff', 'igual');
  });
});
