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
import docs from '../../components/compras/TabRecepcionDeposito.module.css';
import imputaciones from '../../components/compras/PanelImputaciones.module.css';
import discard from '../../components/tactical/TacticalDescartar.module.css';
import tacticals from '../../components/tacticals/tacticalDialogos.module.css';
import whatsapp from '../../components/whatsappBandeja/WhatsappBandeja.module.css';
import mailboxes from '../../components/PanelMailBuzones.module.css';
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

// The app's own overlays that used to sit lower than the window, by their real class.
const LAYERS = {
  'Recepción de depósito, documentos': docs.docsOverlay,
  Imputaciones: imputaciones.modalOverlay,
  'Tactical, descartar': discard.overlay,
  'Tacticals, aprobar o anular': tacticals.overlay,
  'WhatsApp, ficha del cliente': `${whatsapp.panel} ${whatsapp.hoja} ${whatsapp.panelAbierto}`,
  'Admin → Mail, quién ve el buzón': mailboxes.panel,
};

const App = ({ dialog = false, layer }) => (
  <MemoryRouter>
    <div className={layout.mainContent}>
      <h1>Clientes</h1>
      {layer && <div className={LAYERS[layer]} data-testid="layer" style={{ minHeight: 200 }} />}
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

  it.each(Object.keys(LAYERS))('stays under: %s', async (layer) => {
    await page.viewport(width, height);
    setTheme(theme);
    await render(<App layer={layer} />);
    useMailComposeStore.getState().open({ buzon_id: 1 });
    await expect.element(page.getByRole('button', { name: 'Enviar', exact: true })).toBeInTheDocument();
    const over = page.getByTestId('layer').element();
    const a = over.getBoundingClientRect();
    const b = box();
    // The middle of where both are: the WhatsApp sheet and its side panel leave part of the window in view.
    const x = (Math.max(a.left, b.left) + Math.min(a.right, b.right)) / 2;
    const y = (Math.max(a.top, b.top) + Math.min(a.bottom, b.bottom)) / 2;
    if (getComputedStyle(over).position !== 'fixed') return; // WhatsApp on a wide screen: a column, not a layer
    await expect.poll(() => over.contains(document.elementFromPoint(x, y))).toBe(true);
  });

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
    const send = () => page.getByRole('button', { name: 'Enviar', exact: true }).element().getBoundingClientRect();
    expect(send().bottom).toBeLessThanOrEqual(height);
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
    expect(send().bottom).toBeLessThanOrEqual(height);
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
