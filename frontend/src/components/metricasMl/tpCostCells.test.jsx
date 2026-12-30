/**
 * "Costo TP" of each row (owner 30/12: "falta la columna costo tp [...] no hay forma de ver cuál es el costo tp de la
 * fila"): the product's unit cost today and the TP store's part of the period's cost, on the board and on the phone.
 */
import { describe, it, expect } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { TpCostPeriodCell, TpCostUnitCell } from './tpCostCells';
import { buildBoardColumns } from './metricasMlColumns';
import BoardCard from './mobile/BoardCard';
import { figurasOcultas } from '../../utils/metricasMlCanal';
import { withTp } from './tpFixtures';

const UNIT = { costo: 118.4, moneda: 'USD', gbp_list: false, tipo_cambio: 1500, costo_ars: 177600 };
const unitCell = (figures) => render(<TpCostUnitCell figures={figures} />).container;
const periodCell = (row) => render(<TpCostPeriodCell row={row} />).container;

describe('Costo TP unit.', () => {
  it('is in the currency it is loaded in, with its pesos on hover', () => {
    const cell = unitCell({ unit: UNIT, unit_read: true });
    expect(cell).toHaveTextContent(/^USD 118,40$/);
    expect(cell.firstChild).toHaveAttribute('title', 'Costo de hoy en la lista TP\nEn pesos: $ 177.600,00 (TC 1500)');

    const pesos = unitCell({ unit: { ...UNIT, costo: 9000, moneda: 'ARS', tipo_cambio: null, costo_ars: 9000 }, unit_read: true });
    expect(pesos).toHaveTextContent(/^\$ 9\.000,00$/);
    expect(pesos.firstChild).toHaveAttribute('title', 'Costo de hoy en la lista TP');
  });

  it('says when the GBP list stands in', () => {
    expect(unitCell({ unit: { ...UNIT, gbp_list: true }, unit_read: true })).toHaveTextContent('USD 118,40lista GBP');
  });

  it('says "sin costo TP" only when that is known', () => {
    expect(unitCell({ unit: null, unit_read: true })).toHaveTextContent(/^sin costo TP$/);
    // A group, a failed read, or a cost this user may not see (its numbers come blank).
    for (const figures of [{ unit: null, unit_read: false }, undefined, { unit: { ...UNIT, costo: null }, unit_read: true }]) {
      expect(unitCell(figures)).toHaveTextContent(/^—$/);
    }
  });
});

describe('Costo TP del período', () => {
  const row = (units, tp_cost, tp_incompletos = 0) => ({ units, tp_incompletos, tp_cost });

  it('is alone when every sale is the TP store\'s', () => {
    expect(periodCell(row(3, { units: 3, period: 532800 }))).toHaveTextContent(/^\$ 532\.800,00$/);
  });

  it('says which part of the row is the TP store\'s, and how many sales lack a cost', () => {
    expect(periodCell(row(342, { units: 100, period: 17760000 }))).toHaveTextContent('$ 17.760.000,00100 de 342 u. en tienda TP');
    expect(periodCell(row(3, { units: 3, period: 177600 }, 2))).toHaveTextContent('2 ventas sin costo TP');
    expect(periodCell(row(3, { units: 3, period: 177600 }, 1))).toHaveTextContent(/1 venta sin costo TP$/);
  });

  it('never shows 0 for what is not known', () => {
    expect(periodCell(row(1, { units: 1, period: null }, 1))).toHaveTextContent(/^sin costo TP$/);
    expect(periodCell(row(5, { units: 0, period: null }))).toHaveTextContent(/^—$/);
    // Blanked for a user without the cost permission.
    expect(periodCell(row(5, { units: null, period: null }))).toHaveTextContent(/^—$/);
  });
});

describe('the columns', () => {
  const ids = (options) => buildBoardColumns({ canSeeMargin: true, periodLabel: 'mes', groupBy: 'product', ...options }).map((c) => c.id);

  it('come with "Costos TP" on, next to Costo SI unit., which stays', () => {
    const on = ids({ tpOn: true });
    expect(on.slice(on.indexOf('costo_si'), on.indexOf('costo_si') + 3)).toEqual(['costo_si', 'tp_cost_unit', 'tp_cost_period']);
    expect(ids({})).not.toContain('tp_cost_unit');
  });

  it('need the cost permission and are never of the TP-Link user', () => {
    expect(ids({ tpOn: true, canSeeMargin: false }).join()).not.toContain('tp_cost');
    expect(ids({ tpOn: true, margenCompleto: false }).join()).not.toContain('tp_cost');
    expect(ids({ tpSolo: true }).join()).not.toContain('tp_cost');
    const hidden = figurasOcultas('todo', (code) => code !== 'ventas_fuera.ver_costo');
    expect(hidden.has('tp_cost_unit') && hidden.has('tp_cost_period')).toBe(true);
  });
});

describe('the phone card', () => {
  const card = (props) => {
    const [row] = withTp().rows;
    render(<BoardCard row={row} path={[row.key]} kind="product" canSeeMargin expanded={new Set()} subRows={{}} onToggleExpand={() => {}} now={new Date()} {...props} />);
    fireEvent.click(screen.getAllByRole('button')[0]);
  };

  it('has both costs with "Costos TP" on', () => {
    card({ tpOn: true });
    expect(screen.getByText('Costo TP unit.').nextSibling).toHaveTextContent('USD 118,40');
    expect(screen.getByText('Costo TP del período').nextSibling).toHaveTextContent('100 de 342 u. en tienda TP');
  });

  it('has none with it off', () => {
    card({ tpOn: false });
    expect(screen.queryByText(/Costo TP/)).not.toBeInTheDocument();
  });
});
