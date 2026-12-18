/**
 * Sell in amount owed in the LIST (owner 18/12): "me fijo en la lista y no dice lo que dijimos que iba a decir". The
 * TPLINK LOYALTY row read "ARS 0 · USD 57.791,82" (what costo SI took off: the period plus the stock on hand). It must
 * read what the supplier owes: the period's purchase invoices less credit notes, in USD and in pesos, plus the
 * purchased total; never the stock on hand, never "ARS 0", never a sum across currencies. Shaped like bono 98.
 */
import { useState } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TacticalFila from './TacticalFila';
import { TACTICAL_REBATE } from './tacticalsFixtures';

const part = (usd, ars) => ({ by_currency: usd ? [{ currency: 'USD', ...usd }] : [], ars });

// Bono 98 in prod (gbs 18/12): invoices USD 858,674.40 -> 30,912.28 owed, credit notes, net USD 30,882.16
// (ARS 49,353,890.04); costo SI took off USD 57,791.82 (period + stock on hand).
const AMOUNT_OWED = {
  invoices: part({ units: 26330, purchased: '858674.40', owed: '30912.28' }, { units: 26330, purchased: '1235000000.00', owed: '49402000.00' }),
  credit_notes: part({ units: 15, purchased: '836.50', owed: '30.11' }, { units: 15, purchased: '1255000.00', owed: '48109.96' }),
  net: part({ units: 26315, purchased: '857837.90', owed: '30882.16' }, { units: 26315, purchased: '1233745000.00', owed: '49353890.04' }),
  stock_on_hand: part({ units: 21156, purchased: '746653.83', owed: '26879.54' }, { units: 21156, purchased: '1000000000.00', owed: '40000000.00' }),
};

const LOYALTY = {
  ...TACTICAL_REBATE,
  id: 62,
  nombre: 'TPLINK LOYALTY',
  marca: 'TP-LINK',
  moneda: 'USD',
  fecha_desde: '2026-10-01',
  fecha_hasta: '2026-12-31',
  lineas: [
    {
      ...TACTICAL_REBATE.lineas[0],
      id: 98,
      marca: 'TP-LINK',
      valor: '3.6',
      tope_monto: null,
      moneda: 'USD',
      unidades_usadas: 47486,
      monto_usado: '57791.82',
      montos_usados: [
        { moneda: 'ARS', monto: '0.00' },
        { moneda: 'USD', monto: '57791.82' },
      ],
      amount_owed: AMOUNT_OWED,
    },
  ],
};

function Fila({ tactical }) {
  const [abierto, setAbierto] = useState(false);
  return (
    <table>
      <TacticalFila tactical={tactical} abierto={abierto} onAlternar={() => setAbierto((a) => !a)} />
    </table>
  );
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2026, 11, 18, 10));
});

afterEach(() => {
  vi.useRealTimers();
});

describe('TacticalFila — a % cost bonus reads what its supplier owes', () => {
  it('the row says "A cobrar USD 30.882,16", not the costo SI discount nor "ARS 0"', async () => {
    render(<Fila tactical={LOYALTY} />);

    const fila = within(screen.getByRole('row', { name: /TPLINK LOYALTY/ }));
    expect(fila.getByText('A cobrar USD 30.882,16')).toBeInTheDocument();
    expect(fila.queryByText(/57\.791,82/)).not.toBeInTheDocument();
    expect(fila.queryByText(/ARS 0/)).not.toBeInTheDocument();
  });

  it('its line shows the owed amount, its pesos and the purchased total', async () => {
    render(<Fila tactical={LOYALTY} />);
    await userEvent.click(screen.getByRole('button', { name: 'Ver las líneas de TPLINK LOYALTY' }));

    const linea = within(screen.getByText('Marca TP-LINK').closest('tr'));
    expect(linea.getByText('USD 30.882,16')).toBeInTheDocument();
    expect(linea.getByText('≈ ARS 49.353.890,04 en pesos')).toBeInTheDocument();
    expect(linea.getByText('Comprado USD 857.837,90')).toBeInTheDocument();
    expect(linea.queryByText(/57\.791,82/)).not.toBeInTheDocument();
  });
});
