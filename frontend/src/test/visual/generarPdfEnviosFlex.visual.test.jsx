/**
 * Envíos Flex → "Generar PDF" (handoffs/etiquetas-pdf-solo-elite-tarea.md): real CSS, real Chromium, invented data, in
 * light and dark. The button, the menu with the mensajería and the address type, and the result with its counts and
 * the download: nothing wraps or overflows the modal sideways.
 *   VITE_GENERAR_PDF_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/generarPdfEnviosFlex.visual.test.jsx
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import GenerarPdf from '../../components/enviosFlex/GenerarPdf';

vi.mock('../../services/api', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(async () => ({
      data: {
        generados: 37,
        ya_tenian: 12,
        fallidos: 1,
        pdf_id: 'p1',
        error: 'No se puede imprimir',
        anteriores: [{ id: 'p0', created_at: '2026-12-17T11:42:00-03:00', cantidad: 12 }],
      },
    })),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
}));

const LOGISTICAS = [
  { id: 1, nombre: 'Elite', activa: true },
  { id: 2, nombre: 'Moto Sur Logística Integral', activa: true },
  { id: 3, nombre: 'Rayo Express', activa: true },
];

const SHOTS_DIR = import.meta.env.VITE_GENERAR_PDF_SHOTS_DIR;

const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const expectInsideModal = () => {
  const modal = document.querySelector('.modal-tesla');
  expect(modal.scrollWidth).toBeLessThanOrEqual(modal.clientWidth + 1);
  const right = modal.getBoundingClientRect().right;
  for (const el of modal.querySelectorAll('button, select')) {
    expect(el.getBoundingClientRect().right).toBeLessThanOrEqual(right);
    expect(el.getBoundingClientRect().height).toBeLessThanOrEqual(44);
  }
};

describe('Envíos Flex Generar PDF (visual)', () => {
  for (const theme of ['light', 'dark']) {
    it(`button, menu and result, ${theme}`, async () => {
      await page.viewport(1280, 800);
      setTheme(theme);
      document.body.style.background = 'var(--cf-bg-app)';
      const screen = await render(
        <div style={{ display: 'flex', gap: 8, padding: 24 }}>
          <GenerarPdf logisticas={LOGISTICAS} fechaDesde="2026-12-16" fechaHasta="2026-12-17" />
        </div>,
      );
      const boton = screen.getByRole('button', { name: /Generar PDF/ });
      await expect.element(boton).toBeVisible();
      expect(boton.element().getBoundingClientRect().height).toBeLessThanOrEqual(40);
      await shot(`01-boton-${theme}`);

      await userEvent.click(boton);
      await userEvent.selectOptions(screen.getByLabelText('Mensajería'), '1');
      expectInsideModal();
      await shot(`02-menu-${theme}`);

      await userEvent.click(screen.getByRole('button', { name: 'Generar', exact: true }));
      await expect.element(screen.getByRole('status')).toBeVisible();
      await expect.element(screen.getByRole('button', { name: /Descargar PDF/ })).toBeVisible();
      expectInsideModal();
      await shot(`03-resultado-${theme}`);
    });
  }
});
