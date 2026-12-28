/**
 * What a bulk price calculation (Calcular Web Transf. / Calcular PVP) left without a price: the window that names the
 * products and why, in a real browser at 1440 and 390, both themes. With `VITE_SIN_CALCULAR_SHOTS_DIR` it takes the
 * review screenshots. Invented data.
 */
import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import CalcularWebModal from '../../components/CalcularWebModal';

const SHOTS_DIR = import.meta.env.VITE_SIN_CALCULAR_SHOTS_DIR;
const REASONS = ['sin_costo', 'sin_iva', 'sin_comision_clasica', 'preservar_porcentaje', 'error_calculo'];
const SKIPPED = Array.from({ length: 24 }, (_, i) => ({
  item_id: i + 1,
  codigo: `77900000${String(10000 + i)}`,
  descripcion: `Cámara IP domo de demostración con un nombre bastante largo, modelo ${i + 1}`,
  reason: REASONS[i % REASONS.length],
}));

beforeEach(() => {
  vi.spyOn(api, 'post').mockResolvedValue({ data: { procesados: 180, calculated: 176, skipped: SKIPPED } });
});
afterAll(() => vi.restoreAllMocks());

describe.each([
  [1440, 900],
  [390, 844],
])('at %i px', (width, height) => {
  it.each(['light', 'dark'])('names the products left without a price, %s theme', async (theme) => {
    await page.viewport(width, height);
    setTheme(theme);
    const onClose = vi.fn();
    render(<CalcularWebModal itemIds={[1, 2, 3]} onClose={onClose} onSuccess={vi.fn()} showToast={vi.fn()} />);
    // Escape on the confirmation goes back to the form, with what was typed.
    await userEvent.click(page.getByRole('button', { name: 'Calcular Precios' }));
    await expect.element(page.getByRole('button', { name: 'Confirmar' })).toBeVisible();
    await userEvent.keyboard('{Escape}');
    await expect.element(page.getByRole('button', { name: 'Confirmar' })).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();

    await userEvent.click(page.getByRole('button', { name: 'Calcular Precios' }));
    await userEvent.click(page.getByRole('button', { name: 'Confirmar' }));

    await expect.element(page.getByText('176 productos calculados. 24 productos quedaron sin calcular:')).toBeVisible();
    const box = document.querySelector('.modal-tesla').getBoundingClientRect();
    expect(box.left).toBeGreaterThanOrEqual(0);
    expect(box.right).toBeLessThanOrEqual(width);
    expect(box.bottom).toBeLessThanOrEqual(height + 1);
    // The reason is the point of the list: in sight without a sideways scroll.
    const reason = page.getByRole('cell', { name: 'Sin costo' }).first().element().getBoundingClientRect();
    expect(reason.right).toBeLessThanOrEqual(box.right);
    await expect.element(page.getByRole('button', { name: 'Cerrar', exact: true })).toBeInViewport();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/sin-calcular-${width}-${theme}.png` });

    await userEvent.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
