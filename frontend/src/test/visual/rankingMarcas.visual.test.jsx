/**
 * "Ranking de marcas" with every figure at once (owner 28/12) -- the real panel, real CSS, real Chromium, INVENTED
 * data. At a computer's and a phone's widths, light and dark: the five brands with their five figures, none cut or on
 * top of another, each under (computer) or next to (phone) its name, and nothing scrolls sideways.
 *
 *   VITE_RANKING_MARCAS_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/rankingMarcas.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import '../../styles/theme.css';
import '../../styles/design-tokens.css';
import '../../index.css';
import api from '../../services/api';
import RankingMarcas from '../../components/metricasMl/RankingMarcas';

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));

const SHOTS_DIR = import.meta.env.VITE_RANKING_MARCAS_SHOTS_DIR;

// The longest figures and name a brand may bring, with and without sell out.
const ROWS = [
  ['Marca Demo Uno', 21650, 31840, 1248210300.5, 206120400.2, 14.6, 216402100.2, 15.3],
  ['Marca Demo con un Nombre Largo de Verdad que no Termina', 1980, 2310, 18730200, 2410500.3, 14.8, null, null],
  ['Marca Demo Tres', 1100, 1205, 9870400.4, -1320600, -15.4, null, null],
  ['Marca Demo Cuatro', 840, 902, 21450600.75, 2980100.1, 16.1, 3050200.4, 16.5],
  ['Marca Demo Cinco', 590, 615, 39120800, null, null, null, null],
].map(([title, operations, units, gross, tg, markup, tgSo, markupSo], i) => ({
  key: `demo-${i}`,
  title,
  operations,
  units,
  gross,
  total_gauss: tg,
  markup_pct: markup,
  sell_in_out: tgSo == null ? null : { total_gauss: tgSo, markup_pct: markupSo },
}));

const FIGURES = ['Ventas', 'Monto', 'Unidades', 'Ganancia', 'Markup'];
const shown = (el) => el.getClientRects().length > 0;

// No text of the cell passes its edges (an inline text can, without the cell scrolling).
const expectInside = (cell) => {
  const box = cell.getBoundingClientRect();
  for (const text of cell.querySelectorAll('span, strong')) {
    if (!shown(text)) continue;
    expect(text.getBoundingClientRect().right, text.textContent).toBeLessThanOrEqual(box.right + 0.5);
    expect(text.getBoundingClientRect().left, text.textContent).toBeGreaterThanOrEqual(box.left - 0.5);
  }
};

beforeEach(() => {
  api.get.mockReset();
  api.get.mockResolvedValue({ data: { rows: ROWS } });
});

describe.each(['light', 'dark'])('Ranking de marcas (visual, %s)', (theme) => {
  it.each([1440, 1024, 920, 830, 390, 360])('every figure of the five brands fits at %i', async (width) => {
    await page.viewport(width, 900);
    document.documentElement.setAttribute('data-theme', theme);
    // Narrow is the panel, not the window: at 830 the table would pass its edge.
    const phone = width <= 830;
    const screen = await render(
      <div style={{ padding: 12, background: 'var(--cf-bg-app)' }}>
        <RankingMarcas params={{ canal: 'ml' }} canSeeMargin conSellOut />
      </div>,
    );
    await expect.element(screen.getByText('Marca Demo Cinco')).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(width);

    const rows = [...document.querySelectorAll('tbody tr')];
    expect(rows).toHaveLength(5);
    const card = document.querySelector('section').getBoundingClientRect();
    for (const row of rows) expect(row.getBoundingClientRect().right).toBeLessThanOrEqual(card.right - 16);
    const heads = [...document.querySelectorAll('thead th')].slice(2);
    expect(heads.map((th) => th.textContent)).toEqual(FIGURES);
    expect(heads.every((th) => shown(th) !== phone)).toBe(true);
    // App-wide rule: every column title is centred, Puesto and Marca too.
    for (const th of document.querySelectorAll('thead th')) expect(getComputedStyle(th).textAlign).toBe('center');
    for (const row of rows) {
      const cells = [...row.querySelectorAll('[data-figure]')];
      expect(cells.map((cell) => cell.firstChild.textContent)).toEqual(FIGURES);
      for (const cell of cells) {
        expect(shown(cell.firstChild)).toBe(phone);
        expect(cell.getBoundingClientRect().right).toBeLessThanOrEqual(width);
        expectInside(cell);
      }
      // The brand's name keeps enough room to be told apart.
      expect(row.querySelector('th').getBoundingClientRect().width).toBeGreaterThan(110);
    }
    // The figure it is ordered by stands out; the others look alike.
    const weights = [...rows[0].querySelectorAll('[data-figure] strong')].map((el) => Number(getComputedStyle(el).fontWeight));
    expect(weights).toEqual([700, 400, 400, 400, 400]);
    if (SHOTS_DIR) await page.elementLocator(document.querySelector('section')).screenshot({ path: `${SHOTS_DIR}/panel-${width}-${theme}.png` });

    await screen.getByRole('button', { name: 'Ganancia' }).click();
    await expect.poll(() => getComputedStyle(rows[0].querySelector('[data-figure="total_gauss"] strong')).fontWeight).toBe('700');
    if (SHOTS_DIR && width !== 1024) await page.elementLocator(document.querySelector('section')).screenshot({ path: `${SHOTS_DIR}/panel-por-ganancia-${width}-${theme}.png` });
    screen.unmount();
  });
});
