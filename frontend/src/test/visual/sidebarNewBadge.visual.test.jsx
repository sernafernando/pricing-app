import { expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import Sidebar from '../../components/Sidebar';
import api, { marcasPmAPI, menuPersonalAPI } from '../../services/api';
import { contrastRatio, setTheme, tokenColor } from './visualHelpers';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (permission) => permission === 'deposito.load_serials', tieneAlgunPermiso: () => false }),
}));
vi.mock('../../store/authStore', () => ({ useAuthStore: (selector) => selector({ user: { id: 3012 } }) }));

const captureDir = import.meta.env.VITE_NEW_BADGE_SHOTS_DIR;
const cases = ['light', 'dark'].flatMap((theme) => [1440, 390].map((width) => ({ theme, width })));

const paintedContrast = (element) => {
  const canvas = document.createElement('canvas');
  const context = canvas.getContext('2d');
  context.fillStyle = tokenColor('--cf-bg-sidebar');
  context.fillRect(0, 0, 1, 1);
  for (const node of [element.closest('a'), element]) {
    context.fillStyle = getComputedStyle(node).backgroundColor;
    context.fillRect(0, 0, 1, 1);
  }
  const [r, g, b] = context.getImageData(0, 0, 1, 1).data;
  return contrastRatio(getComputedStyle(element).color, `rgb(${r}, ${g}, ${b})`);
};

it.each(cases)('Nuevo stays readable before and after entering ($theme, $width)', async ({ theme, width }) => {
  vi.setSystemTime(new Date('2026-12-30T15:00:00Z'));
  localStorage.clear();
  vi.spyOn(api, 'get').mockResolvedValue({ data: [] });
  vi.spyOn(marcasPmAPI, 'misTitularidades').mockResolvedValue({ data: { total: 0 } });
  vi.spyOn(menuPersonalAPI, 'get').mockResolvedValue({ data: { ocultos: [], inicio: null } });
  try {
    await page.viewport(width, 820);
    setTheme(theme);
    const screen = await render(<MemoryRouter initialEntries={['/']}><Sidebar mobileOpen={width === 390} /></MemoryRouter>);
    await page.getByRole('button', { name: 'Operaciones' }).click();
    const link = page.getByRole('link', { name: /Seriar productos/ });
    const badge = link.getByText('Nuevo', { exact: true });
    await expect.element(badge).toBeVisible();
    if (captureDir) await page.screenshot({ path: `${captureDir}/${theme}-${width}-unvisited.png`, element: link.element().closest('aside') });
    const initialBackground = getComputedStyle(badge.element()).backgroundColor;
    const initialContrast = paintedContrast(badge.element());
    await link.click();
    await expect.element(badge).toBeVisible();
    if (captureDir) await page.screenshot({ path: `${captureDir}/${theme}-${width}-visited.png`, element: link.element().closest('aside') });
    const style = getComputedStyle(badge.element());
    expect(style.backgroundColor).not.toBe(initialBackground);
    expect(initialContrast).toBeGreaterThanOrEqual(4.5);
    expect(paintedContrast(badge.element())).toBeGreaterThanOrEqual(4.5);
    expect(badge.element().getBoundingClientRect().right).toBeLessThanOrEqual(width);
    screen.unmount();
  } finally {
    vi.useRealTimers();
    vi.restoreAllMocks();
  }
});
