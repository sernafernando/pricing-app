import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import ErpStockCell from './ErpStockCell';
import { TotalStockCell } from './MetricsCells';

describe('ErpStockCell', () => {
  it('groups thousands like the Full and total stock beside it', () => {
    render(
      <>
        <ErpStockCell erpStock={{ quantity: 12500 }} />
        <TotalStockCell total={12520} />
      </>,
    );
    expect(screen.getByText('12.500')).toBeInTheDocument();
    expect(screen.getByText('12.520')).toBeInTheDocument();
  });

  it('shows an unknown ERP stock as "—" and a zero as "Sin stock ERP"', () => {
    const { container } = render(<ErpStockCell erpStock={{ quantity: null }} />);
    expect(container).toHaveTextContent('—');
    render(<ErpStockCell erpStock={{ quantity: 0 }} />);
    expect(screen.getByTitle('Sin stock ERP')).toHaveTextContent('0');
  });
});

describe('ErpStockCell — open purchase orders (D3d)', () => {
  it('shows the pending units apart from the stock, which stays the same figure', () => {
    render(<ErpStockCell erpStock={{ quantity: 12, ocPendiente: 40 }} />);
    expect(screen.getByText('12')).toBeInTheDocument();
    expect(screen.getByText('+40 en OC')).toHaveAttribute(
      'title',
      '40 unidades pendientes de ingresar por orden de compra abierta',
    );
  });

  it('marks a product at zero that has units coming', () => {
    render(<ErpStockCell erpStock={{ quantity: 0, ocPendiente: 5 }} />);
    expect(screen.getByTitle('Sin stock ERP')).toHaveTextContent('0');
    expect(screen.getByText('+5 en OC')).toBeInTheDocument();
  });

  it('shows no chip without an open purchase order', () => {
    render(<ErpStockCell erpStock={{ quantity: 12, ocPendiente: null }} />);
    expect(screen.queryByText(/en OC/)).not.toBeInTheDocument();
  });
});
