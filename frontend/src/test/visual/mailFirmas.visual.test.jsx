/**
 * Mail signatures (handoffs/mail-firmas-tarea.md): real page next to the real sidebar, real CSS, real Chromium,
 * invented data, at 1440 in light and dark. "Mi firma" edits the signature as the mail shows it (logo | divider |
 * text); the composer shows the signature under the message with the choice between mine, the mailbox's and none, and
 * still docks inside the screen; Admin → Mail lists everyone's and the mailboxes' with centered headers. With
 * `VITE_MAIL_FIRMAS_SHOTS_DIR` it also takes the PR screenshots.
 *
 *   VITE_MAIL_FIRMAS_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/mailFirmas.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import MailBandeja from '../../pages/MailBandeja';
import ComposeWindow from '../../components/mail/ComposeWindow';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import Admin from '../../pages/Admin';
import Sidebar from '../../components/Sidebar';
import layout from '../../components/AppLayout.module.css';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));

const SHOTS_DIR = import.meta.env.VITE_MAIL_FIRMAS_SHOTS_DIR;
const ROOT_ID = 'capturas-root';
// A logo drawn inline, so the capture needs no network; the real one is the company's https logo.
const LOGO =
  'data:image/svg+xml;utf8,' +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="180" height="120"><rect width="180" height="120" rx="12" fill="#1f4e8c"/><text x="90" y="72" font-family="Arial" font-size="34" fill="#fff" text-anchor="middle">DEMO</text></svg>',
  );
const CONTENIDO =
  '<p><strong>Ana Torres</strong></p><p>Ejecutiva comercial</p><p><a href="mailto:ana.torres@example.com">ana.torres@example.com</a></p>' +
  '<p><a href="tel:+541140000000">+54 11 4000-0000</a></p><p><a href="https://www.example.com">www.example.com</a></p>';
const MIA = { logo_url: LOGO, contenido: CONTENIDO, cargo: 'Ejecutiva comercial', telefono: '+54 11 4000-0000', html: '', guardada: true };
const DE_CASILLA = {
  logo_url: LOGO,
  contenido: '<p><strong>Ventas</strong></p><p><span style="color: #1f4e8c">Atención de lunes a viernes de 9 a 18</span></p><p><a href="mailto:ventas@example.com">ventas@example.com</a></p>',
};

const BUZONES = [
  { id: 1, direccion: 'ventas@example.com', nombre: 'Ventas', activo: true, tiene_password: true, ultimo_error: null, usuario_ids: [1], rol_ids: [], imap_host: 'imap.example.com', smtp_host: 'smtp.example.com', usuario: 'ventas@example.com', imap_puerto: 993, smtp_puerto: 465, carpeta_enviados: 'Sent' },
];
const MENSAJE = {
  id: 1, buzon_id: 1, entrante: true, leido: true, de: 'compras@distribuidora-demo.com', de_nombre: 'Laura Gómez',
  para: ['ventas@example.com'], cc: [], contraparte: 'compras@distribuidora-demo.com', asunto: 'Pedido de cotización: 40 routers AX3000',
  fecha: '2026-12-16T15:41:00Z', extracto: '¿Nos pueden pasar precio y plazo de entrega?', tiene_adjuntos: false, vinculo: null,
};
const ABIERTO = { ...MENSAJE, texto: 'Hola, ¿nos pueden pasar precio y plazo de entrega para 40 unidades?', texto_visible: 'Hola, ¿nos pueden pasar precio y plazo de entrega para 40 unidades?', html: null, adjuntos: [], hilo: [] };
const FIRMA_GUARDADA = { logo_url: null, contenido: '<p>Bruno</p>', cargo: null, telefono: null, html: '', guardada: true };
const LISTADO = {
  usuarios: [
    { usuario_id: 1, nombre: 'Ana Torres', email: 'ana.torres@example.com', firma: FIRMA_GUARDADA },
    { usuario_id: 2, nombre: 'Bruno Díaz', email: 'bruno.diaz@example.com', firma: null },
    { usuario_id: 3, nombre: 'Carla Méndez', email: null, firma: null },
  ],
  buzones: [
    { buzon_id: 1, direccion: 'ventas@example.com', nombre: 'Ventas', general: true, firma: FIRMA_GUARDADA },
    { buzon_id: 2, direccion: 'ana.torres@example.com', nombre: 'Ana Torres', general: false, firma: null },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  useMailComposeStore.setState(emptyCompose);
  api.get.mockImplementation((url) => {
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: BUZONES });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 1, no_leidos: 0, mensajes: [MENSAJE] } });
    if (url.startsWith('/mail/mensajes/')) return Promise.resolve({ data: ABIERTO });
    if (url === '/mail/firmas/mia') return Promise.resolve({ data: MIA });
    if (url === '/mail/firmas/opciones')
      return Promise.resolve({ data: { general: true, propia: MIA, buzon: DE_CASILLA, predeterminada: 'propia' } });
    if (url === '/mail/firmas') return Promise.resolve({ data: LISTADO });
    if (url === '/mail/firmas/buzones/1')
      return Promise.resolve({ data: { ...DE_CASILLA, cargo: null, telefono: null, html: '', guardada: true } });
    if (url === '/mail/buzones') return Promise.resolve({ data: BUZONES });
    if (url === '/usuarios')
      return Promise.resolve({ data: LISTADO.usuarios.map((u) => ({ id: u.usuario_id, nombre: u.nombre })) });
    if (url === '/roles') return Promise.resolve({ data: [{ id: 1, nombre: 'Ventas' }] });
    return Promise.resolve({ data: url === '/tipo-cambio/actual' ? null : [] });
  });
});

const shot = async (name, element = document.getElementById(ROOT_ID)) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element });
};

const renderEn = (ruta, pantalla) =>
  render(
    <MemoryRouter initialEntries={[ruta]}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden="false">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            {pantalla}
          </main>
        </div>
      </div>
      <ComposeWindow />
    </MemoryRouter>,
  );

describe.each(['light', 'dark'])('Mail signatures (%s)', (theme) => {
  beforeEach(async () => {
    await page.viewport(1440, 900);
    setTheme(theme);
  });

  it('Mi firma: the signature is edited as the mail shows it, logo | divider | text', async () => {
    renderEn('/mail', <MailBandeja />);
    await userEvent.click(page.getByRole('button', { name: 'Mi firma' }));
    await expect.element(page.getByLabelText('Cargo')).toHaveValue('Ejecutiva comercial');
    const logo = page.getByAltText('Logo de la firma').element().getBoundingClientRect();
    const texto = page.getByLabelText('Texto de la firma').element().getBoundingClientRect();
    expect(Math.round(logo.width)).toBe(90);
    expect(texto.left).toBeGreaterThan(logo.right); // text to the right of the logo, as in the mail
    await expect.element(page.getByRole('toolbar', { name: 'Formato de la firma' })).toBeVisible();
    await shot(`despues-01-mi-firma-${theme}`, document.body);
  });

  it('compose: the signature sits under the message, can be swapped, and the composer still docks inside', async () => {
    renderEn('/mail', <MailBandeja />);
    await userEvent.click(page.getByText('Pedido de cotización: 40 routers AX3000', { exact: true }));
    await userEvent.click(page.getByRole('button', { name: 'Responder' }));
    const message = page.getByRole('textbox', { name: 'Mensaje', exact: true });
    const reply = 'Hola Laura, te paso precio por 40 unidades.';
    await userEvent.type(message, reply);
    await expect.element(message).toHaveTextContent(reply);
    const firma = page.getByLabelText('Firma', { exact: true });
    await expect.element(firma).toHaveValue('propia');
    await expect.element(page.getByLabelText('Texto de la firma')).toHaveTextContent('Ana Torres');
    const dock = page.getByRole('form', { name: 'Redactar mail' }).element().getBoundingClientRect();
    expect(dock.right).toBeLessThanOrEqual(1440);
    expect(dock.bottom).toBeLessThanOrEqual(900);
    const messageBounds = message.element().getBoundingClientRect();
    expect(messageBounds.height).toBeGreaterThanOrEqual(80); // the message keeps room to write
    // The signature scrolls with the message: Enviar stays inside the docked composer.
    const enviar = page.getByRole('button', { name: /Enviar/ }).element().getBoundingClientRect();
    expect(enviar.bottom).toBeLessThanOrEqual(dock.bottom);
    await shot(`despues-02-redactar-mi-firma-${theme}`);
    await userEvent.selectOptions(firma, 'buzon');
    await expect.element(page.getByLabelText('Texto de la firma')).toHaveTextContent('Atención de lunes a viernes');
    await shot(`despues-03-redactar-firma-casilla-${theme}`);
  });

  it('admin (direction A): everyone\'s and the mailboxes\' signatures, centered headers, rows that line up, edit in the side panel', async () => {
    renderEn('/admin', <Admin />);
    await userEvent.click(page.getByRole('button', { name: /^Mail$/ }));
    const usuarios = page.getByRole('table', { name: 'Firmas por persona' });
    await expect.element(usuarios).toBeVisible();
    for (const th of document.querySelectorAll('table[aria-label^="Firmas"] th')) {
      expect(getComputedStyle(th).textAlign).toBe('center');
    }
    for (const tr of document.querySelectorAll('table[aria-label^="Firmas"] tbody tr')) {
      const fondos = [...tr.children].map((td) => Math.round(td.getBoundingClientRect().bottom));
      expect(new Set(fondos).size, tr.textContent).toBe(1);
    }
    usuarios.element().scrollIntoView();
    await shot(`despues-04-admin-firmas-${theme}`);
    await userEvent.click(page.getByRole('button', { name: 'Editar firma de ventas@example.com' }));
    // Direction A: the edit opens in the side panel on the right, like "Quién ve", never a centered modal.
    const panel = page.getByRole('complementary', { name: 'Firma de ventas@example.com' });
    await expect.element(panel.getByRole('button', { name: 'Guardar firma' })).toBeVisible();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    const caja = panel.element().getBoundingClientRect();
    expect(Math.round(caja.right)).toBe(window.innerWidth);
    expect(caja.left).toBeGreaterThan(window.innerWidth / 2);
    expect(Math.round(caja.width)).toBe(560); // room for the signature as the mail shows it
    await shot(`despues-05-admin-editar-casilla-${theme}`, document.body);
  });
});
