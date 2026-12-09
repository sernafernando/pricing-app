import { describe, it, expect, vi } from 'vitest';
import { kpisTienda } from './tiendaKpis';

describe('Tienda KPIs — the ERP-creation card is "Altas (7 días)"', () => {
  it('retitles the card and keeps its filter', () => {
    const aplicar = vi.fn();
    const card = kpisTienda({ nuevos_ultimos_7_dias: 4 }, { limpiar: vi.fn(), aplicar }).find((kpi) => kpi.id === 'nuevos');
    expect(card.titulo).toBe('Altas (7 días)');
    expect(card.label).toBe('✨ Altas (7 días)');
    card.subItems[0].onClick();
    expect(aplicar).toHaveBeenCalledWith({ nuevos: 'ultimos_7_dias' });
  });
});
