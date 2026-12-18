/**
 * Sell in bono 98 TP-LINK 3.6 % "monto a cobrar" (owner 18/12, S1-S3) -- real CSS in Chromium, both themes. Invented
 * demo data. With `VITE_SELL_IN_AMOUNT_OWED_SHOTS_DIR` it takes the screenshots.
 *
 *   VITE_SELL_IN_AMOUNT_OWED_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual sellInAmountOwed
 */
import { describe, it, expect } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import SellInBonoAmountOwed from '../../components/sellIn/SellInBonoAmountOwed';

const SHOTS_DIR = import.meta.env.VITE_SELL_IN_AMOUNT_OWED_SHOTS_DIR;
const part = (usd, ars) => ({ by_currency: [{ currency: 'USD', ...usd }], ars });
const AMOUNT_OWED = {
  invoices: part({ units: 26330, purchased: '858674.40', owed: '30912.28' }, { units: 26330, purchased: '1030409280.00', owed: '37094734.08' }),
  credit_notes: part({ units: 15, purchased: '836.50', owed: '30.11' }, { units: 15, purchased: '1003800.00', owed: '36136.80' }),
  net: part({ units: 26315, purchased: '857837.90', owed: '30882.16' }, { units: 26315, purchased: '1029405480.00', owed: '37058597.28' }),
  stock_on_hand: part({ units: 21156, purchased: '746653.83', owed: '26879.54' }, { units: 21156, purchased: '895984596.00', owed: '32255445.60' }),
};

describe.each(['light', 'dark'])('Sell in monto a cobrar (%s)', (theme) => {
  it('shows the table with the stock apart', async () => {
    setTheme(theme);
    await page.viewport(1440, 900);
    const screen = await render(
      <div style={{ padding: 24, maxWidth: 900, background: 'var(--cf-bg-page)' }}>
        <SellInBonoAmountOwed amountOwed={AMOUNT_OWED} />
      </div>,
    );
    await expect.element(screen.getByText('A cobrar', { exact: true })).toBeVisible();
    await expect.element(screen.getByText(/Stock en depósito al inicio/)).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/sell-in-monto-a-cobrar-${theme}.png` });
  });

  it('fits the Sell In side panel at its default width without cutting the table', async () => {
    // Owner 18/12: "el cuadro se ve cortado". The panel's default `lg` width is 560px; its body pads both sides.
    setTheme(theme);
    await page.viewport(1440, 900);
    const screen = await render(
      <div style={{ width: 520, background: 'var(--cf-bg-page)' }}>
        <SellInBonoAmountOwed amountOwed={AMOUNT_OWED} />
      </div>,
    );
    const table = screen.getByRole('table').element();
    const scroller = table.parentElement;
    expect(scroller.scrollWidth).toBeLessThanOrEqual(scroller.clientWidth);
  });
});
