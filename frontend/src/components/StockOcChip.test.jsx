import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import StockOcChip, { StockConOc } from './StockOcChip';

describe('StockOcChip — units pending on open purchase orders', () => {
  it('shows "+N en OC" with the units formatted es-AR and an explaining label', () => {
    render(<StockOcChip ocPendiente={1234} />);
    const chip = screen.getByText('+1.234 en OC');
    expect(chip).toHaveAttribute('title', '1.234 unidades pendientes de ingresar por orden de compra abierta');
    expect(chip).toHaveAttribute('aria-label', '1.234 unidades pendientes de ingresar por orden de compra abierta');
  });

  it('keeps decimals only when the quantity has them', () => {
    render(<StockOcChip ocPendiente={2.5} />);
    expect(screen.getByText('+2,5 en OC')).toBeInTheDocument();
  });

  it.each([null, undefined, 0, -3])('renders nothing when oc_pendiente is %s', (value) => {
    const { container } = render(<StockOcChip ocPendiente={value} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('StockConOc — a stock figure with its pending purchase orders beside it', () => {
  it('shows the stock unchanged and the chip apart from it', () => {
    render(<StockConOc stock={7} ocPendiente={20} />);
    expect(screen.getByText('7')).toBeInTheDocument();
    expect(screen.getByText('+20 en OC')).toBeInTheDocument();
    expect(screen.getByText('7')).not.toHaveTextContent('20');
  });

  it('shows only the stock when there is no open purchase order', () => {
    const { container } = render(<StockConOc stock={7} ocPendiente={null} />);
    expect(container).toHaveTextContent(/^7$/);
  });
});
