/**
 * The chat of a document beside it (380 px) and on a phone, in both themes: nothing leaves its card, with the people list
 * open and a file ready to send. Real Chromium geometry, invented data. Screenshots only with `VITE_CHAT_SHOTS_DIR`
 * (a DEV aid, never a committed baseline).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import DocumentMessages from '../../components/documentMessages/DocumentMessages';
import api from '../../services/api';
import { answerChat } from '../documentMessagesFixtures';

vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const SHOTS_DIR = import.meta.env.VITE_CHAT_SHOTS_DIR;

beforeEach(() => {
  api.get.mockImplementation(answerChat());
});

describe.each([
  { width: 1440, box: 380, theme: 'light' },
  { width: 1440, box: 380, theme: 'dark' },
  { width: 390, box: 374, theme: 'light' },
  { width: 390, box: 374, theme: 'dark' },
])('document chat at $width px, $theme', ({ width, box, theme }) => {
  it('fits its card', async () => {
    await page.viewport(width, 1100);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(
      <div style={{ width: box, padding: 4 }}>
        <DocumentMessages kind="sales_order" documentId={41} />
      </div>,
    );
    await expect.element(screen.getByText('Creó la venta')).toBeVisible();
    const card = screen.getByRole('region', { name: 'Mensajes e historial' }).element();
    const fits = () => {
      const { right } = card.getBoundingClientRect();
      for (const element of card.querySelectorAll('*')) {
        expect(element.getBoundingClientRect().right).toBeLessThanOrEqual(right);
      }
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    };
    fits();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/chat-${width}-${theme}.png`, fullPage: true });

    const file = new File(['%PDF'], 'lista-de-precios-con-un-nombre-bastante-largo-de-diciembre.pdf');
    await userEvent.upload(screen.getByLabelText('Archivos').element(), file);
    await userEvent.type(screen.getByRole('textbox', { name: 'Mensaje' }), 'Lo ve @an');
    const option = screen.getByRole('option', { name: 'Ana Demo Paz' });
    await expect.element(option).toBeVisible();
    // Over the rest of the chat, not behind it.
    const { left, top, height } = option.element().getBoundingClientRect();
    expect(document.elementFromPoint(left + 10, top + height / 2)).toBe(option.element());
    fits();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/mencionar-${width}-${theme}.png`, fullPage: true });
  });
});
