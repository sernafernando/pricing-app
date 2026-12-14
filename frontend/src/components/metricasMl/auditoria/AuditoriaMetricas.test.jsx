import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import AuditoriaValorStock from './AuditoriaValorStock';
import StockAuditTable from './StockAuditTable';
import OcultarSinStock from './OcultarSinStock';
import { flattenAudit } from './stockAuditRows';
import { AUDIT_COLUMN_OPTIONS } from './auditOptions';
import { AUDIT_SORTS, auditEmptyMessage, openAuditPublication } from './auditParams';
import { AUDIT_NOTEBOOK, stockAuditResponse } from '../../../test/visual/stockAuditFixtures';

describe('Valor stock card (metricas-auditoria S4)', () => {
  it('is ONE card with ERP, Full and total, each in USD and ARS', () => {
    const data = stockAuditResponse();
    render(<AuditoriaValorStock audit={{ data, error: null, reload: () => {} }} />);
    const card = screen.getByRole('region', { name: 'Valor stock' });
    for (const [label, money] of [
      ['Valor stock ERP', data.kpis.erp],
      ['Valor stock Full', data.kpis.full],
      ['Valor stock total', data.kpis.total],
    ]) {
      const cell = within(card).getByText(label).parentElement;
      expect(cell.textContent).toContain(`USD ${new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 }).format(money.usd)}`);
      expect(cell.textContent).toContain(`$ ${new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 }).format(money.ars)}`);
    }
    // The other cards of the old audit are not ported.
    expect(screen.queryByText('Unidades')).toBeNull();
    expect(screen.queryByText('Con stock sin publicación activa')).toBeNull();
    expect(screen.queryByText('Productos con stock')).toBeNull();
  });

  it('an error offers a retry', () => {
    const reload = vi.fn();
    render(<AuditoriaValorStock audit={{ data: null, error: new Error('x'), reload }} />);
    screen.getByRole('button', { name: 'Reintentar' }).click();
    expect(reload).toHaveBeenCalled();
  });
});

describe('Audit table (metricas-auditoria S5)', () => {
  const renderTable = () =>
    render(
      <StockAuditTable
        audit={{ rows: flattenAudit([AUDIT_NOTEBOOK], new Set(), {}), data: { tipo_cambio: 1000 }, toggle: () => {}, loadMore: () => {} }}
        canSeeSales
        canSeeMargin
        arrange={(columns) => columns}
        nivel="producto"
        onDrill={() => {}}
        sort={null}
        onSort={() => {}}
        onSelectItem={() => {}}
      />,
    );

  it('from Rotación brings only Última venta, Ageing and Cobertura', () => {
    renderTable();
    const shown = screen.getAllByRole('columnheader').map((th) => th.textContent.trim());
    expect(shown).toEqual(expect.arrayContaining(['Última venta', 'Ageing', 'Cobertura']));
    expect(shown).not.toContain('Veces');
    expect(AUDIT_COLUMN_OPTIONS.map(({ id }) => id)).not.toContain('rotacion');
    expect(AUDIT_SORTS).not.toHaveProperty('rotacion');
  });

  it('keeps the rest of the audit table as it was', () => {
    renderTable();
    const shown = screen.getAllByRole('columnheader').map((th) => th.textContent.trim());
    for (const header of ['Actual', 'Actual c/ SO', 'Facturado 30D', 'Total Gauss 30D']) expect(shown).toContain(header);
    expect(AUDIT_COLUMN_OPTIONS.map(({ id }) => id)).toEqual(
      expect.arrayContaining(['unidades_erp', 'unidades_full', 'valor_erp', 'valor_full', 'valor_total', 'unidades_7d', 'unidades_30d', 'markup', 'markup_siso', 'markup_30d', 'facturado_30d', 'total_gauss_30d']),
    );
  });
});

describe('Ocultar sin stock (metricas-auditoria S6)', () => {
  it('is a switch that asks for the other state', () => {
    const onChange = vi.fn();
    render(<OcultarSinStock value={false} onChange={onChange} />);
    const chip = screen.getByRole('switch', { name: 'Ocultar sin stock' });
    expect(chip).toHaveAttribute('aria-checked', 'false');
    chip.click();
    expect(onChange).toHaveBeenCalledWith(true);
  });
});

describe('a publication of the audit opens in Publicaciones ML (metricas-auditoria S5)', () => {
  it('its panel there, in a new tab: Métricas has no publication panel', () => {
    const open = vi.spyOn(window, 'open').mockImplementation(() => null);
    openAuditPublication({ item_id: 'MLA1900000001' });
    expect(open).toHaveBeenCalledWith('/ml-publicaciones?sel=MLA1900000001', '_blank', 'noopener');
    open.mockRestore();
  });

  it('with "Ocultar sin stock" off, the empty table does not speak of stock', () => {
    expect(auditEmptyMessage(false)).toBe('Ningún producto coincide con los filtros');
    expect(auditEmptyMessage(true)).toBe('Ningún producto con stock coincide con los filtros');
  });
});
