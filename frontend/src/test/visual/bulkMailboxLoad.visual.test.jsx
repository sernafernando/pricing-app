/**
 * Mail "Cargar varios" (mail bulk mailbox load, S1-S4) -- real CSS in Chromium, both themes: the pasted rows reviewed,
 * with the ones that will not be created and why. Invented demo data. With `VITE_BULK_MAILBOX_LOAD_SHOTS_DIR` it takes
 * the screenshots.
 *
 *   VITE_BULK_MAILBOX_LOAD_SHOTS_DIR=<dir> pnpm exec vitest run --project=visual bulkMailboxLoad
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import BulkMailboxLoad from '../../components/mail/BulkMailboxLoad';

const SHOTS_DIR = import.meta.env.VITE_BULK_MAILBOX_LOAD_SHOTS_DIR;

vi.mock('../../services/api', () => ({
  default: {
    post: vi.fn(() =>
      Promise.resolve({
        data: {
          ready: 3,
          rows: [
            { line: 2, address: 'ventas@empresa-demo.com.ar', name: 'ventas', status: 'ready', reason: null },
            { line: 3, address: 'compras@empresa-demo.com.ar', name: 'compras', status: 'ready', reason: null },
            { line: 4, address: 'info@empresa-demo.com.ar', name: 'info', status: 'skipped', reason: 'address_exists' },
            { line: 5, address: 'soporte@empresa-demo.com.ar', name: 'soporte', status: 'skipped', reason: 'missing_password' },
            { line: 6, address: 'admin@otro-demo.com', name: 'admin', status: 'skipped', reason: 'unknown_domain' },
            { line: 7, address: 'facturacion@empresa-demo.com.ar', name: 'facturacion', status: 'ready', reason: null },
            { line: 8, address: 'rrhh-empresa-demo', name: 'rrhh', status: 'skipped', reason: 'invalid_email' },
          ],
        },
      }),
    ),
  },
}));

const SHEET = [
  'Cuenta\tMail\tl0071635.ferozo.com\tPW',
  'ventas\tventas@empresa-demo.com.ar\t\t********',
  'compras\tcompras@empresa-demo.com.ar\t\t********',
].join('\n');

describe.each(['light', 'dark'])('Mail cargar varios (%s)', (theme) => {
  it('reviews the pasted rows and flags the ones that will not be created', async () => {
    setTheme(theme);
    await page.viewport(1440, 900);
    const screen = await render(
      <div style={{ padding: 24, maxWidth: 960, background: 'var(--cf-bg-page)' }}>
        <BulkMailboxLoad onClose={() => {}} onCreated={() => {}} />
      </div>,
    );
    await screen.getByLabelText(/Pegá las filas/).fill(SHEET);
    await screen.getByRole('button', { name: 'Revisar' }).click();
    await expect.element(screen.getByText('Dominio no configurado en Mail Dominios')).toBeVisible();
    await expect.element(screen.getByRole('button', { name: 'Crear 3 buzones' })).toBeVisible();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/mail-cargar-varios-${theme}.png` });
  });
});

