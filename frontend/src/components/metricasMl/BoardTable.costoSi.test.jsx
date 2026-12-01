/**
 * The informative Costo SI column of the Métricas ML board (owner L75: "poder traer el costo si de manera informativa
 * porque solo trae el costo totalizado"): each product's CURRENT unit costo SI (`rows[].costo_si`) next to the
 * period's frozen total ("Costo"). Read only, never a sort; a product without a cost says so, never 0.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import BoardTable from './BoardTable';
import { buildBoardColumns } from './metricasMlColumns';

const COSTO_SI = {
  costo: 120.5,
  moneda: 'USD',
  fuente: 'costo_si',
  desde: '2026-11-02',
  tipo_cambio: 1000,
  tipo_cambio_fecha: '2026-11-30',
  costo_ars: 120500,
};

const row = (fields) => ({
  key: '11',
  product_item_id: 11,
  title: 'Router AX55',
  sku: 'SKU-11',
  marca: 'TP-Link',
  publications_count: 1,
  units: 1,
  units_24h: 0,
  units_3d: 0,
  units_7d: 0,
  units_15d: 0,
  units_30d: 1,
  gross: 200,
  total_gauss: 30,
  markup_pct: 30,
  series_units_90d: [],
  series_markup_90d: [],
  alerts: [],
  costo_si: null,
  ...fields,
});

function renderBoard(rows, { columns, groupBy = 'product' } = {}) {
  render(
    <BoardTable
      rows={rows}
      columns={columns ?? buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy })}
      groupBy={groupBy}
      canSeeMargin
      expanded={new Set()}
      subRows={{}}
      onToggleExpand={() => {}}
      sort="gross"
      sortDesc
      onSort={() => {}}
      now={new Date('2026-09-30T18:00:00Z')}
    />,
  );
}

const cells = (id) => [...document.querySelectorAll(`td[data-col-id="${id}"]`)];

describe('BoardTable: Costo SI unit. (L75)', () => {
  it('shows the current unit costo SI in its currency, with its date and pesos in the tooltip, next to the Costo', () => {
    renderBoard([row({ costo_si: COSTO_SI })]);

    const header = screen.getByRole('columnheader', { name: 'Costo SI unit.' });
    expect(header).toHaveAttribute('title', expect.stringContaining('actual'));
    // The column's tooltip explains the cell's marks: the list cost standing in, and a product without a cost.
    expect(header.getAttribute('title')).toContain('«lista»');
    expect(header.getAttribute('title')).toContain('«sin costo»');
    // Informative: no sort button.
    expect(header.querySelector('button')).toBeNull();
    const ids = [...document.querySelectorAll('thead tr:last-child th')].map((th) => th.textContent);
    expect(ids.indexOf('Costo SI unit.')).toBe(ids.indexOf('Costo') + 1);

    const [cell] = cells('costo_si');
    expect(cell).toHaveTextContent('USD 120,50');
    expect(cell.querySelector('[title]').getAttribute('title')).toContain('Costo SI desde 02/11/26');
    expect(cell.querySelector('[title]').getAttribute('title')).toContain('En pesos: $ 120.500,00');
  });

  it('a list cost standing in is tagged "lista"', () => {
    renderBoard([row({ costo_si: { ...COSTO_SI, moneda: 'ARS', fuente: 'lista', desde: null, costo: 900 } })]);

    expect(cells('costo_si')[0]).toHaveTextContent('$ 900,00 lista');
  });

  it('a product without a cost reads "sin costo", never 0', () => {
    renderBoard([row({ costo_si: null })]);

    expect(cells('costo_si')[0]).toHaveTextContent('sin costo');
    expect(cells('costo_si')[0]).not.toHaveTextContent('0');
  });

  it('a group row and a "sin producto" row have no product: a dash', () => {
    renderBoard([row({ key: 'g', level: 'marca', child_level: 'categoria', products_count: 3 })], { groupBy: 'group' });
    expect(cells('costo_si')[0]).toHaveTextContent('—');
  });

  it('a "sin producto" row of the sales por fuera has a dash too', () => {
    renderBoard([row({ key: '-5', product_item_id: -5 })]);
    expect(cells('costo_si')[0]).toHaveTextContent('—');
  });

  it('is a profit column: without the margin view there is none, and tplink.solo never has it', () => {
    expect(buildBoardColumns({ canSeeMargin: false, periodLabel: 'mes', groupBy: 'product' }).map((c) => c.id)).not.toContain(
      'costo_si',
    );
    expect(
      buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', tpSolo: true }).map((c) => c.id),
    ).not.toContain('costo_si');
  });
});

describe('BoardTable: header groups follow the column order (L75)', () => {
  it('each run of a group gets one header over its columns, in the order the columns come', () => {
    const all = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product' });
    const pick = (...ids) => ids.map((id) => all.find((col) => col.id === id));
    renderBoard([row({})], { columns: pick('producto', 'stock', 'ageing', 'units', 'units_7d', 'gross') });

    const heads = [...document.querySelectorAll('thead tr:first-child th')];
    expect(heads.map((th) => [th.textContent, th.colSpan])).toEqual([
      ['Producto', 1],
      ['Rotación', 2],
      ['Ventas (unidades)', 2],
      ['Resultado financiero', 1],
    ]);
  });

  it('the Canal column moved away from the product gets an empty group header, never a second "Producto"', () => {
    const all = buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', canal: 'todo' });
    const pick = (...ids) => ids.map((id) => all.find((col) => col.id === id));
    renderBoard([row({ canal: 'ml' })], { columns: pick('producto', 'units', 'canal') });

    const heads = [...document.querySelectorAll('thead tr:first-child th')];
    expect(heads.map((th) => th.textContent)).toEqual(['Producto', 'Ventas (unidades)', '']);
  });
});
