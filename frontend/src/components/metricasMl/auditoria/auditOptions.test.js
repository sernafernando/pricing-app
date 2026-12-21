import { describe, expect, it } from 'vitest';
import { auditColumnOptions } from './auditOptions';

const ids = (options) => options.map((option) => option.id);
const labels = (options) => options.map((option) => option.label);
const all = { canSeeSales: true, canSeeMargin: true };

describe('auditColumnOptions and the period (auditoria-stock-kpis S6, S8)', () => {
  it('adds the period units column and names the period figures by the period', () => {
    const options = auditColumnOptions({ ...all, periodLabel: '3M' });
    expect(ids(options)).toContain('unidades_periodo');
    expect(labels(options)).toContain('Ventas 3M');
    expect(labels(options)).toContain('Facturado 3M');
  });

  it('with the 30D period adds no second "Ventas 30D" column (it would repeat unidades_30d)', () => {
    const options = auditColumnOptions({ ...all, periodLabel: '30D' });
    expect(ids(options)).not.toContain('unidades_periodo');
    expect(labels(options).filter((label) => label === 'Ventas 30D')).toHaveLength(1);
  });

  it('with the 7D period adds no second "Ventas 7D" column (it would repeat unidades_7d)', () => {
    const options = auditColumnOptions({ ...all, periodLabel: '7D' });
    expect(ids(options)).not.toContain('unidades_periodo');
    expect(labels(options).filter((label) => label === 'Ventas 7D')).toHaveLength(1);
  });

  it('without a period keeps the 30D columns as they were', () => {
    const options = auditColumnOptions(all);
    expect(ids(options)).not.toContain('unidades_periodo');
    expect(labels(options)).toContain('Facturado 30D');
  });
});
