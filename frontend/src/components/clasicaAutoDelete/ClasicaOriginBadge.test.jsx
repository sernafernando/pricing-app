/** Badge of a Clásica price set by the automatic deletion rule (clasica-auto-delete S7). */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import ClasicaOriginBadge from './ClasicaOriginBadge';

const AVERAGE = {
  kind: 'average',
  markup: 23.5,
  price: 12345,
  since: '2026-12-21T12:00:00Z',
  reasons: ['no_stock'],
  average_sales_count: 8,
};
const SAFETY = { kind: 'safety', markup: 20, price: 9000, since: '2026-12-21T12:00:00Z', reasons: ['paused', 'no_stock'], average_sales_count: null };

describe('ClasicaOriginBadge', () => {
  it('renders nothing for a normal price', () => {
    const { container } = render(<ClasicaOriginBadge origin={null} />);
    expect(container).toBeEmptyDOMElement();
    const again = render(<ClasicaOriginBadge />);
    expect(again.container).toBeEmptyDOMElement();
  });

  it('shows a text badge for the average markup with its tooltip', () => {
    render(<ClasicaOriginBadge origin={AVERAGE} />);
    const badge = screen.getByText('Prom.');
    expect(badge).toHaveAttribute('data-clasica-origin', 'average');
    const title = badge.getAttribute('title');
    expect(title).toContain('markup promedio (últimas 8 operaciones en Clásica)');
    expect(title).toContain('23,50 %');
    expect(title).toContain('$ 12.345,00');
    expect(title).toContain('desde 21/12/2026');
    expect(title).toContain('Regla: sin stock.');
    expect(badge.getAttribute('aria-label')).toContain('Markup promedio');
  });

  it('shows a different text badge for the safety markup, with every rule', () => {
    render(<ClasicaOriginBadge origin={SAFETY} />);
    const badge = screen.getByText('Seg.');
    expect(badge).toHaveAttribute('data-clasica-origin', 'safety');
    expect(badge.getAttribute('title')).toContain('markup de seguridad');
    expect(badge.getAttribute('title')).toContain('Regla: publicaciones pausadas y sin stock.');
    expect(badge.className).not.toBe(screen.queryByText('Prom.')?.className);
  });

  it('says when the safety markup replaced an average without Clásica sales', () => {
    render(<ClasicaOriginBadge origin={{ ...SAFETY, average_fallback: true }} />);
    const badge = screen.getByText('Seg.');
    expect(badge.getAttribute('title')).toContain('markup de seguridad (sin ventas en Clásica para el promedio)');
  });
});
