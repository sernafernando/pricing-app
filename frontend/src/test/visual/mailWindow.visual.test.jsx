/**
 * The floating compose window over another page: bottom-right and inside the screen, the page beside it still usable,
 * under the app's dialogs, a thin bar when minimized, and the whole page (under the top bar) on a phone. With
 * VITE_MAIL_CHIPS_SHOTS_DIR it also writes the screenshots. Invented data.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import ComposeWindow from '../../components/mail/ComposeWindow';
import ModalTesla from '../../components/ModalTesla';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import layout from '../../components/AppLayout.module.css';
import '../../styles/design-tokens.css';
import '../../styles/components.css';
import '../../styles/buttons-tesla.css';
import '../../styles/modals-tesla.css';
import '../../styles/table-tesla.css';
import '../../styles/theme.css';

vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

const SHOTS_DIR = import.meta.env.VITE_MAIL_CHIPS_SHOTS_DIR;
const TOP_BAR = 56;

// eslint-disable-next-line react/prop-types
const App = ({ dialog = false }) => (
  <MemoryRouter>
    <div className={layout.mainContent}>
      <h1>Clientes</h1>
      <table className="table-tesla">
        <tbody>
          {Array.from({ length: 14 }, (_, i) => (
            <tr key={i}>
              <td>Cliente Demo {i + 1}</td>
              <td>Zona {i + 1}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    <ComposeWindow />
    <ModalTesla isOpen={dialog} onClose={() => {}} title="Un diálogo">
      Texto
    </ModalTesla>
  </MemoryRouter>
);

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: [] });
  useMailComposeStore.setState({ ...emptyCompose, mailboxes: [{ id: 1, direccion: 'ventas@example.com' }] });
});

describe.each([
  [1366, 768, 'light'],
  [1366, 768, 'dark'],
  [1920, 1080, 'light'],
  [1920, 1080, 'dark'],
  [390, 844, 'light'],
  [390, 844, 'dark'],
])('Mail window (%i x %i, %s)', (width, height, theme) => {
  const shot = (name) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/ventana-${name}-${width}-${theme}.png` });
  const phone = width < 600;
  const box = () => page.getByRole('form', { name: 'Redactar mail' }).element().getBoundingClientRect();

  it('floats inside the screen, shrinks to a bar and stays under a dialog', async () => {
    await page.viewport(width, height);
    setTheme(theme);
    const view = await render(<App />);
    useMailComposeStore.getState().open({ buzon_id: 1, para: ['laura@example.org'], asunto: 'Presupuesto' });
    await expect.element(page.getByRole('button', { name: 'Enviar', exact: true })).toBeVisible();
    await shot('abierta');
    expect(box().bottom).toBeLessThanOrEqual(height);
    expect(box().right).toBeLessThanOrEqual(width);
    expect(box().top).toBeGreaterThanOrEqual(TOP_BAR);
    const send = page.getByRole('button', { name: 'Enviar', exact: true }).element().getBoundingClientRect();
    expect(send.bottom).toBeLessThanOrEqual(height);
    if (phone) {
      expect(box().width).toBe(width);
      expect(Math.round(box().height)).toBe(height - TOP_BAR);
    } else {
      expect(box().width).toBe(600);
      const cell = page.getByText('Cliente Demo 9', { exact: true }).element();
      const at = cell.getBoundingClientRect();
      expect(cell.contains(document.elementFromPoint(at.left + 5, at.top + 5))).toBe(true); // the page beside it is free
    }

    await userEvent.fill(page.getByLabelText('Asunto', { exact: true }), 'Presupuesto de equipos');
    useMailComposeStore.getState().open({ buzon_id: 1, asunto: 'Otro' });
    await expect.element(page.getByText('Tenés un mail sin guardar.')).toBeVisible();
    await shot('pregunta');
    expect(send.bottom).toBeLessThanOrEqual(height);
    await userEvent.click(page.getByRole('button', { name: 'Seguir con este' }));

    await userEvent.click(page.getByRole('button', { name: 'Minimizar' }));
    await expect.element(page.getByRole('button', { name: 'Restaurar' })).toBeVisible();
    expect(box().height).toBeLessThanOrEqual(48);
    expect(Math.round(box().bottom)).toBe(height);
    expect(page.getByLabelText('Asunto', { exact: true }).elements().filter((e) => e.offsetParent !== null)).toEqual([]);
    await shot('minimizada');
    await userEvent.click(page.getByText('Presupuesto de equipos'));
    await expect.element(page.getByLabelText('Asunto', { exact: true })).toHaveValue('Presupuesto de equipos');

    await view.rerender(<App dialog />);
    const at = box();
    expect(document.elementFromPoint(at.left + 20, at.top + 20).closest('.modal-overlay-tesla')).not.toBeNull();
  });
});
