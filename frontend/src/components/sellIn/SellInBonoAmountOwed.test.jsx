/**
 * Sell in "monto a cobrar" (owner 18/12, S1-S3): purchased total and amount owed of a cost bonus, credit notes
 * subtracting, the stock on hand apart and informative, USD and ARS side by side and never summed.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import SellInBonoAmountOwed from './SellInBonoAmountOwed';

const part = (usd, ars) => ({
  by_currency: usd ? [{ currency: 'USD', ...usd }] : [],
  ars: ars ?? { units: 0, purchased: '0.00', owed: '0.00' },
});

// Bono 98 TP-LINK 3.6 %: invoices USD 858,674.40 -> 30,912.28; one credit note; stock on hand apart.
const AMOUNT_OWED = {
  invoices: part(
    { units: 26330, purchased: '858674.40', owed: '30912.28' },
    { units: 26330, purchased: '1030409280.00', owed: '37094734.08' },
  ),
  credit_notes: part(
    { units: 100, purchased: '20000.00', owed: '720.00' },
    { units: 100, purchased: '24000000.00', owed: '864000.00' },
  ),
  net: part(
    { units: 26230, purchased: '838674.40', owed: '30192.28' },
    { units: 26230, purchased: '1006409280.00', owed: '36230734.08' },
  ),
  stock_on_hand: part(
    { units: 21156, purchased: '746653.83', owed: '26879.54' },
    { units: 21156, purchased: '895984596.00', owed: '32255445.46' },
  ),
};

const row = (name) => screen.getByText(name).closest('tr');

describe('SellInBonoAmountOwed', () => {
  it('renders nothing without amount_owed', () => {
    const { container } = render(<SellInBonoAmountOwed amountOwed={undefined} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('shows invoices, credit notes and the net amount owed in the product currency', () => {
    render(<SellInBonoAmountOwed amountOwed={AMOUNT_OWED} />);
    const invoices = within(row('Facturas del período'));
    expect(invoices.getByText('USD 858.674,40')).toBeInTheDocument();
    expect(invoices.getByText('USD 30.912,28')).toBeInTheDocument();
    expect(invoices.getByText('26.330')).toBeInTheDocument();
    expect(within(row('A cobrar')).getByText('USD 30.192,28')).toBeInTheDocument();
  });

  it('shows the credit notes as subtracting (negative)', () => {
    render(<SellInBonoAmountOwed amountOwed={AMOUNT_OWED} />);
    const notes = within(row('Notas de crédito'));
    expect(notes.getByText('−USD 20.000,00')).toBeInTheDocument();
    expect(notes.getByText('−USD 720,00')).toBeInTheDocument();
  });

  it('shows the stock on hand apart, labeled informative, and not in A cobrar', () => {
    render(<SellInBonoAmountOwed amountOwed={AMOUNT_OWED} />);
    const stock = within(row('Stock en depósito al inicio (informativo, no se cobra)'));
    expect(stock.getByText('USD 746.653,83')).toBeInTheDocument();
    expect(stock.getByText('USD 26.879,54')).toBeInTheDocument();
    const net = within(row('A cobrar')).getByText('USD 30.192,28').closest('tbody');
    expect(net).not.toBe(row('Stock en depósito al inicio (informativo, no se cobra)').closest('tbody'));
    expect(within(row('A cobrar')).queryByText('USD 26.879,54')).not.toBeInTheDocument();
  });

  it('shows USD and the ARS total as separate rows, never summed', () => {
    render(<SellInBonoAmountOwed amountOwed={AMOUNT_OWED} />);
    const net = within(row('A cobrar').closest('tbody'));
    expect(net.getByText('$ 36.230.734,08')).toBeInTheDocument();
    expect(net.getByText('USD 30.192,28')).toBeInTheDocument();
    expect(screen.queryByText(/USD 30\.192,28 \+/)).not.toBeInTheDocument();
  });

  it('labels every column header, the concept one for screen readers', () => {
    render(<SellInBonoAmountOwed amountOwed={AMOUNT_OWED} />);
    for (const name of ['Concepto', 'Moneda', 'Unidades', 'Total comprado', 'Monto a cobrar']) {
      expect(screen.getByRole('columnheader', { name })).toBeInTheDocument();
    }
  });

  it('keeps an ARS product row apart from the ARS total, each its own row (no duplicate keys)', () => {
    const mixed = {
      ...AMOUNT_OWED,
      invoices: {
        by_currency: [
          { currency: 'ARS', units: 10, purchased: '10000.00', owed: '360.00' },
          { currency: 'USD', units: 150, purchased: '25000.00', owed: '900.00' },
        ],
        ars: { units: 160, purchased: '38010000.00', owed: '1368360.00' },
      },
    };
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    render(<SellInBonoAmountOwed amountOwed={mixed} />);
    const invoices = within(row('Facturas del período').closest('tbody'));
    expect(invoices.getByText('$ 10.000,00')).toBeInTheDocument();
    expect(invoices.getByText('$ 38.010.000,00')).toBeInTheDocument();
    expect(invoices.getAllByRole('row')).toHaveLength(3);
    expect(error.mock.calls.flat().join(' ')).not.toMatch(/same key/);
    error.mockRestore();
  });

  it('shows a dash for a part with nothing', () => {
    const empty = { ...AMOUNT_OWED, credit_notes: part(null, null), stock_on_hand: part(null, null) };
    render(<SellInBonoAmountOwed amountOwed={empty} />);
    expect(within(row('Notas de crédito')).getAllByText('—').length).toBeGreaterThan(0);
  });
});
