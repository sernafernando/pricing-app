/**
 * Tacticals list, a % cost bonus (owner 18/12): the TPLINK LOYALTY row and its line read "A cobrar" (the period's
 * invoices less credit notes), its pesos and the purchased total; centered headers. Invented demo data shaped like
 * bono 98. With `VITE_TACTICAL_AMOUNT_OWED_SHOTS_DIR` it takes the screenshots.
 *
 *   VITE_TACTICAL_AMOUNT_OWED_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual tacticalAmountOwed
 */
import { describe, it, expect } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import TacticalFila from '../../components/tacticals/TacticalFila';
import { TACTICAL_REBATE } from '../../components/tacticals/tacticalsFixtures';

const SHOTS_DIR = import.meta.env.VITE_TACTICAL_AMOUNT_OWED_SHOTS_DIR;
const part = (usd, ars) => ({ by_currency: [{ currency: 'USD', ...usd }], ars });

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
      montos_usados: [{ moneda: 'USD', monto: '57791.82' }],
      amount_owed: {
        invoices: part({ units: 26330, purchased: '858674.40', owed: '30912.28' }, { units: 26330, purchased: '1235000000.00', owed: '49402000.00' }),
        credit_notes: part({ units: 15, purchased: '836.50', owed: '30.11' }, { units: 15, purchased: '1255000.00', owed: '48109.96' }),
        net: part({ units: 26315, purchased: '857837.90', owed: '30882.16' }, { units: 26315, purchased: '1233745000.00', owed: '49353890.04' }),
        stock_on_hand: part({ units: 21156, purchased: '746653.83', owed: '26879.54' }, { units: 21156, purchased: '1000000000.00', owed: '40000000.00' }),
      },
    },
  ],
};

describe.each(['light', 'dark'])('Tacticals list, a percent cost bonus reads A cobrar (%s)', (theme) => {
  it('shows the row and its open line', async () => {
    setTheme(theme);
    await page.viewport(1440, 700);
    const screen = await render(
      <div style={{ padding: 24, background: 'var(--cf-bg-page)' }}>
        <table style={{ width: '100%' }}>
          <TacticalFila tactical={LOYALTY} abierto onAlternar={() => {}} />
        </table>
      </div>,
    );
    await expect.element(screen.getByText('A cobrar USD 30.882,16').first()).toBeVisible();
    await expect.element(screen.getByText('≈ ARS 49.353.890,04 en pesos')).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/tactical-a-cobrar-${theme}.png` });
  });
});
