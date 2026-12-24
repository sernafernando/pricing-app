/**
 * Auditoría de stock: "Markup actual c/ SO" next to "Actual" (pubml-markup-siso S1, S3, S4). A product or brand row
 * shows the range of its publications' markup with sell out; a publication row draws the list's cell.
 */
import { describe, it, expect } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import StockAuditTable from './StockAuditTable';
import { flattenAudit } from './stockAuditRows';
import { auditColumnOptions } from './auditOptions';
import { AUDIT_SORTS } from './auditParams';
import { AUDIT_NOTEBOOK, AUDIT_BRAND_DEMO, AUDIT_BUILT_PC, AUDIT_PC_BASE } from '../../../test/visual/stockAuditFixtures';

const renderAudit = (rows, { canSeeMargin = true, canSeeSales = true, nivel = 'producto' } = {}) =>
  render(
    <StockAuditTable
      audit={{ rows, data: { tipo_cambio: 1000 }, toggle: () => {}, loadMore: () => {} }}
      canSeeSales={canSeeSales}
      canSeeMargin={canSeeMargin}
      arrange={(columns) => columns}
      nivel={nivel}
      onDrill={() => {}}
      sort={null}
      onSort={() => {}}
      onSelectItem={() => {}}
    />,
  );

const headers = () => screen.getAllByRole('columnheader').map((th) => th.textContent.trim());
const sisoCell = (container) => container.querySelector('tbody td[data-column="markup_siso"]');

describe('Markup actual c/ SO on Auditoría de stock', () => {
  it('sits right after Actual, sortable, with ver_ganancia only', () => {
    const { unmount } = renderAudit(flattenAudit([{ ...AUDIT_NOTEBOOK, markup_siso: null }], new Set(), {}));
    const shown = headers();
    expect(shown.indexOf('Actual c/ SO')).toBe(shown.indexOf('Actual') + 1);
    expect(Object.keys(AUDIT_SORTS)).toContain('markup_siso');
    unmount();
    renderAudit(flattenAudit([AUDIT_NOTEBOOK], new Set(), {}), { canSeeMargin: false });
    expect(headers()).not.toContain('Actual c/ SO');
  });

  it('is in the column picker next to Actual, only with ver_ganancia, and Real 30D is not duplicated', () => {
    const ids = auditColumnOptions({ canSeeSales: true, canSeeMargin: true }).map((option) => option.id);
    expect(ids.slice(ids.indexOf('markup'), ids.indexOf('markup') + 3)).toEqual(['markup', 'markup_siso', 'markup_30d']);
    expect(ids).not.toContain('markup_sell_30d');
    expect(auditColumnOptions({ canSeeSales: true }).map((option) => option.id)).not.toContain('markup_siso');
  });

  it('a product row shows the range of its publications', () => {
    const { container } = renderAudit(flattenAudit([{ ...AUDIT_NOTEBOOK, markup_siso: { min: -2.5, max: 30 } }], new Set(), {}));
    expect(within(sisoCell(container)).getByText('-2,5% – 30,0%')).toHaveAttribute('data-negative', '');
  });

  it('a brand row (Marca level) shows the range of its products', () => {
    const { container } = renderAudit(flattenAudit([{ ...AUDIT_BRAND_DEMO, markup_siso: { min: 11, max: 32 } }], new Set(), {}), { nivel: 'marca' });
    expect(within(sisoCell(container)).getByText('11,0% – 32,0%')).toBeInTheDocument();
  });

  it('an ERP stock nobody knows reads "—", and the total is said only when Full has units', () => {
    const cells = (full) => {
      const node = { ...AUDIT_NOTEBOOK, erp_sin_dato: true, erp: { unidades: 0, usd: 0, ars: 0 }, full: { unidades: full, usd: full * 10, ars: full * 10000 }, total: { unidades: full, usd: full * 10, ars: full * 10000 } };
      const { container, unmount } = renderAudit(flattenAudit([node], new Set(), {}));
      const texts = ['unidades_erp', 'valor_erp', 'unidades_total', 'valor_total'].map((key) => container.querySelector(`tbody td[data-column="${key}"]`).textContent);
      unmount();
      return texts;
    };
    expect(cells(0)).toEqual(['—', '—', '—', '—']);
    const [erp, erpValue, total, totalValue] = cells(7);
    expect([erp, erpValue]).toEqual(['—', '—']);
    expect(total).toBe('7');
    expect(totalValue).toContain('70');
  });

  it('a stock GBP does not control says "Sin dato", with the number GBP has', () => {
    const nothing = { unidades: 0, usd: null, ars: null };
    const node = { ...AUDIT_NOTEBOOK, publicacion_activa: false, erp_sin_dato: true, unlimited_stock: 99999999, erp: nothing, full: nothing, total: nothing };
    const { container } = renderAudit(flattenAudit([node], new Set(), {}));
    const cell = container.querySelector('tbody td[data-column="unidades_erp"]');
    expect(within(cell).getByText('Sin dato')).toHaveAttribute('title', expect.stringContaining('GBP tiene cargado 99.999.999'));
    expect(container.querySelector('tbody td[data-column="valor_total"]')).toHaveTextContent('—');
    expect(screen.queryByText('Con stock sin publicación activa')).toBeNull();
  });

  it('a PC built from parts says how many can be built in a badge, and has no stock nor value of its own', () => {
    const shown = (node) => {
      const { container, unmount } = renderAudit(flattenAudit([node], new Set(), {}));
      const cells = ['unidades_erp', 'unidades_total', 'valor_erp', 'valor_total'].map((key) => container.querySelector(`tbody td[data-column="${key}"]`).textContent);
      const badge = screen.queryByText(/^Se puede/)?.textContent;
      const warned = screen.queryByText('Con stock sin publicación activa') != null;
      unmount();
      return { cells, badge, warned };
    };
    expect(shown(AUDIT_BUILT_PC)).toEqual({ cells: ['—', '—', '—', '—'], badge: 'Se pueden armar 10', warned: false });
    expect(shown({ ...AUDIT_BUILT_PC, buildable: 1 }).badge).toBe('Se puede armar 1');
    expect(shown({ ...AUDIT_BUILT_PC, buildable: 0 }).badge).toBe('Se pueden armar 0');
    const inFull = { unidades: 2, usd: 800, ars: 800000 };
    expect(shown({ ...AUDIT_BUILT_PC, full: inFull, total: inFull }).cells.slice(0, 2)).toEqual(['—', '2']);
    expect(shown(AUDIT_NOTEBOOK).badge).toBeUndefined();
  });

  it('a base whose stock was read days ago says "Sin dato" and when it was read', () => {
    const { container } = renderAudit(flattenAudit([AUDIT_PC_BASE], new Set(), {}));
    const cell = container.querySelector('tbody td[data-column="unidades_erp"]');
    expect(within(cell).getByText('Sin dato')).toHaveAttribute('title', expect.stringContaining('es del 14/12/2026'));
    expect(container.querySelector('tbody td[data-column="valor_total"]')).toHaveTextContent('—');
  });

  it('a product not to be published says so, instead of asking for a publication', () => {
    const node = { ...AUDIT_NOTEBOOK, publicacion_activa: false };
    const { unmount } = renderAudit(flattenAudit([node], new Set(), {}));
    screen.getByText('Con stock sin publicación activa');
    unmount();
    const marked = renderAudit(flattenAudit([{ ...node, not_published: true }], new Set(), {}));
    screen.getByText('· No se publica');
    expect(screen.queryByText('Con stock sin publicación activa')).toBeNull();
    marked.unmount();
    const banned = renderAudit(flattenAudit([{ ...node, banlisted: true }], new Set(), {}));
    screen.getByText('· En la Banlist');
    expect(screen.queryByText('Con stock sin publicación activa')).toBeNull();
    banned.unmount();
    const part = renderAudit(flattenAudit([{ ...node, not_for_sale: true }], new Set(), {}));
    screen.getByText('· Parte de PC');
    expect(screen.queryByText('Con stock sin publicación activa')).toBeNull();
    part.unmount();
    renderAudit(flattenAudit([{ ...node, production: true }], new Set(), {}));
    expect(screen.getByText('· Producción')).toHaveAttribute('title', expect.stringContaining('Su stock cuenta igual'));
    expect(screen.queryByText('Con stock sin publicación activa')).toBeNull();
  });

  it('a row without a value reads "—"', () => {
    const { container } = renderAudit(flattenAudit([{ ...AUDIT_NOTEBOOK, markup_siso: null }], new Set(), {}));
    expect(sisoCell(container)).toHaveTextContent('—');
  });

  it('a publication row draws the list cell from its own markup_siso', () => {
    const item = { ...AUDIT_NOTEBOOK, item_id: 'MLA1', markup_siso: { min: 12, max: 12, worst: 12, pending: 0, applies: true } };
    const { container } = renderAudit([{ type: 'item', id: 'p#MLA1', depth: 1, item, owner: AUDIT_NOTEBOOK }]);
    expect(within(sisoCell(container)).getByText('12,0%')).toHaveAttribute('title', 'Con sell out al precio de hoy');
  });
});
