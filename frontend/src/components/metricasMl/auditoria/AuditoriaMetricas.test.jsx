import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import AuditoriaValorStock from './AuditoriaValorStock';
import StockAuditTable from './StockAuditTable';
import { flattenAudit } from './stockAuditRows';
import { AUDIT_COLUMN_OPTIONS } from './auditOptions';
import { AUDIT_SORTS, auditEmptyMessage, auditFacetParams, auditRowParams, mayAuditSort, normalizeAuditPresetParams, auditPermissions, effectiveAuditSort, openAuditPublication } from './auditParams';
import { AUDIT_NOTEBOOK, stockAuditResponse } from '../../../test/visual/stockAuditFixtures';

describe('the audit KPI cards (auditoria-stock S7)', () => {
  const money = (value) => new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 }).format(value);
  const strip = () => within(screen.getByRole('region', { name: 'Indicadores de la auditoría de stock' }));
  const cardOf = (label) => within(strip().getByText(label).closest('div').parentElement);

  it('draws ERP, Full and total, each in USD and ARS', () => {
    const data = stockAuditResponse();
    render(<AuditoriaValorStock audit={{ data, error: null, reload: () => {} }} />);
    for (const [label, value] of [
      ['Valor stock ERP', data.kpis.erp],
      ['Valor stock Full', data.kpis.full],
      ['Valor stock total', data.kpis.total],
    ]) {
      const card = cardOf(label);
      card.getByText(`USD ${money(value.usd)}`);
      card.getByText(`$ ${money(value.ars)}`);
    }
  });

  it('draws the units, the products without an active publication and the promo counts', () => {
    const data = stockAuditResponse();
    render(<AuditoriaValorStock audit={{ data, error: null, reload: () => {} }} />);
    const units = cardOf('Unidades');
    for (const [name, value] of [
      ['ERP', data.kpis.erp.unidades],
      ['Full', data.kpis.full.unidades],
      ['Total', data.kpis.total.unidades],
    ]) {
      expect(units.getByText(name).parentElement).toHaveTextContent(new RegExp(`${name}\\s*${money(value)}$`));
    }
    const sin = cardOf('Con stock sin publicación activa');
    sin.getByText('1');
    sin.getByText(`USD ${money(data.kpis.valor_sin_publicacion_activa.usd)} · $ ${money(data.kpis.valor_sin_publicacion_activa.ars)}`);
    const promo = cardOf('Productos con stock');
    expect(promo.getByText('Con promo aplicada').parentElement).toHaveTextContent('Con promo aplicada1');
    expect(promo.getByText('Sin promo aplicada').parentElement).toHaveTextContent('Sin promo aplicada2');
    expect(promo.getByText('Total').parentElement).toHaveTextContent(`Total${data.kpis.productos}`);
  });

  it('the promo counts read "—" while the promotions database does not answer', () => {
    const data = stockAuditResponse();
    data.kpis = { ...data.kpis, productos_con_promo_aplicada: null, productos_sin_promo_aplicada: null };
    render(<AuditoriaValorStock audit={{ data, error: null, reload: () => {} }} />);
    const promo = cardOf('Productos con stock');
    expect(promo.getByText('Con promo aplicada').parentElement).toHaveTextContent('Con promo aplicada—');
    expect(promo.getByText('Sin promo aplicada').parentElement).toHaveTextContent('Sin promo aplicada—');
  });

  it('a hidden card is not drawn; with every card hidden there is no strip', () => {
    const data = stockAuditResponse();
    const { rerender } = render(<AuditoriaValorStock audit={{ data, error: null, reload: () => {} }} isVisible={(id) => id !== 'unidades'} />);
    expect(screen.queryByText('Unidades')).toBeNull();
    screen.getByText('Valor stock total');
    rerender(<AuditoriaValorStock audit={{ data, error: null, reload: () => {} }} isVisible={() => false} />);
    expect(screen.queryByRole('region', { name: 'Indicadores de la auditoría de stock' })).toBeNull();
  });

  it('an answer without KPIs shows nothing rather than failing', () => {
    const { container } = render(<AuditoriaValorStock audit={{ data: {}, error: null, reload: () => {} }} />);
    expect(container).toBeEmptyDOMElement();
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

describe('the period units sort', () => {
  it('is a sales sort, biggest first, and a preset keeps it', () => {
    expect(AUDIT_SORTS.unidades_periodo).toBe('desc');
    expect(mayAuditSort('unidades_periodo', { canSeeSales: true })).toBe(true);
    expect(mayAuditSort('unidades_periodo', { canSeeSales: false })).toBe(false);
    expect(normalizeAuditPresetParams({ orden: 'unidades_periodo', dir: 'desc' })).toEqual({ orden: 'unidades_periodo', dir: 'desc' });
  });

  it('a preset keeps the filters, and the sort and level of the entry are no choice', () => {
    const entry = { nivel: 'marca', orden: 'valor_total', dir: 'desc' };
    expect(normalizeAuditPresetParams(entry)).toEqual({});
    expect(normalizeAuditPresetParams({ ...entry, dir: 'asc' })).toEqual({ orden: 'valor_total', dir: 'asc' });
    expect(normalizeAuditPresetParams({ ...entry, stock: 'anywhere', solo_ventas: '1', agrupar: 'publication' })).toEqual({ stock: 'anywhere', solo_ventas: '1' });
  });
});

describe("Métricas' filters on the audit's rows (auditRowParams)", () => {
  const BOARD = {
    stock: 'anywhere',
    stock_exclude: 'sin_dato',
    solo_con_ventas: true,
    ageing: 'over_60',
    ageing_exclude: 'from_31_to_60',
    alerts: 'pausada_con_stock',
    costo: 'reposicion',
    empresas: 'A',
    vendedores: 'Ana',
    comparar_con: 'anterior',
    publicidad: 'mla',
    costos_tp: true,
  };

  it('reads them off the params the KPIs are asked with, Stock under its own name', () => {
    expect(auditRowParams(BOARD)).toEqual({
      product_stock: 'anywhere',
      product_stock_exclude: 'sin_dato',
      solo_con_ventas: true,
      ageing: 'over_60',
      ageing_exclude: 'from_31_to_60',
      alerts: 'pausada_con_stock',
      costo: 'reposicion',
      empresas: 'A',
      vendedores: 'Ana',
    });
  });

  it('sends what only the KPIs show with the alerts that read it', () => {
    expect(auditRowParams({ ...BOARD, alerts: 'margen_cayendo' })).toMatchObject({ comparar_con: 'anterior', publicidad: 'mla', costos_tp: true });
    const cost = auditRowParams({ ...BOARD, alerts: 'sin_costo' });
    expect(cost.costos_tp).toBe(true);
    expect(cost).not.toHaveProperty('comparar_con');
  });

  it('says the VAT only when it is off, and without Métricas asks for the stock alone', () => {
    expect(auditRowParams({}, { sinIva: true })).toEqual({ con_iva: false });
    expect(auditRowParams({ stock: 'anywhere', solo_con_ventas: true, alerts: 'sin_costo', costos_tp: true }, { canSeeRowFilters: false })).toEqual({
      product_stock: 'anywhere',
    });
  });

  it('the facets read the sales only while a row filter does', () => {
    const period = { canal: 'fuera', dateFrom: '2026-12-01', dateTo: '2026-12-23' };
    expect(auditFacetParams({ ...period, rowParams: { product_stock: 'anywhere', empresas: 'A', con_iva: false } })).toEqual({ product_stock: 'anywhere' });
    expect(auditFacetParams({ ...period, rowParams: { solo_con_ventas: true, empresas: 'A', con_iva: false } })).toEqual({
      canal: 'fuera',
      date_from: '2026-12-01',
      date_to: '2026-12-23',
      solo_con_ventas: true,
      empresas: 'A',
    });
  });
});

describe('a publication of the audit opens in Publicaciones ML (metricas-auditoria S5)', () => {
  it('its panel there, in a new tab: Métricas has no publication panel', () => {
    const open = vi.spyOn(window, 'open').mockImplementation(() => null);
    openAuditPublication({ item_id: 'MLA1900000001' });
    expect(open).toHaveBeenCalledWith('/ml-publicaciones?sel=MLA1900000001', '_blank', 'noopener');
    open.mockRestore();
  });

  it('the empty table speaks of stock only while the products with it are asked for', () => {
    expect(auditEmptyMessage(null)).toBe('Ningún producto coincide con los filtros');
    expect(auditEmptyMessage({ product_stock: 'sin_stock' })).toBe('Ningún producto coincide con los filtros');
    expect(auditEmptyMessage({ product_stock: 'anywhere' })).toBe('Ningún producto con stock coincide con los filtros');
  });
});

describe('what the audit may show follows the channel, as the backend gates it (metricas-auditoria S1)', () => {
  const holds = (...codes) => (codigo) => codes.includes(codigo);
  const FUERA_FIGURAS = ['ventas_fuera.ver_costo', 'ventas_fuera.ver_ganancia', 'ventas_fuera.ver_markup'];

  it('ML: the sales with ml_metricas.ver, the margin with its ganancia too', () => {
    expect(auditPermissions('ml', holds('ml_metricas.ver', 'ml_metricas.ver_ganancia'))).toEqual({ canSeeSales: true, canSeeMargin: true });
    expect(auditPermissions('ml', holds('ml_metricas.ver_ganancia'))).toEqual({ canSeeSales: false, canSeeMargin: false });
  });

  it('Por fuera: the sales without ml_metricas.ver (the backend gates the channel itself)', () => {
    expect(auditPermissions('fuera', holds('ventas_fuera.ver_metricas_pdf')).canSeeSales).toBe(true);
  });

  it('Por fuera and Todo: the margin needs ML ganancia AND every fuera figure', () => {
    expect(auditPermissions('fuera', holds('ml_metricas.ver_ganancia')).canSeeMargin).toBe(false);
    expect(auditPermissions('fuera', holds('ml_metricas.ver_ganancia', 'ventas_fuera.ver_ganancia')).canSeeMargin).toBe(false);
    expect(auditPermissions('fuera', holds('ml_metricas.ver_ganancia', ...FUERA_FIGURAS)).canSeeMargin).toBe(true);
    expect(auditPermissions('todo', holds('ml_metricas.ver', 'ml_metricas.ver_ganancia', ...FUERA_FIGURAS)).canSeeMargin).toBe(true);
  });

  it('a markup order is not asked on Por fuera without the fuera ganancia (the backend would answer 403)', () => {
    const permissions = auditPermissions('fuera', holds('ml_metricas.ver', 'ml_metricas.ver_ganancia'));
    expect(effectiveAuditSort({ key: 'markup', dir: 'desc' }, permissions)).toEqual({ key: 'valor_total', dir: 'desc' });
  });
});
