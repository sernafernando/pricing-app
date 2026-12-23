/**
 * CRM → Mail on a phone or a narrow window: opening a mail shows it over the list, and "Volver a la lista" or the
 * browser's back return to the list where it was. The top bar wraps, so nothing in it is cut. From 1101px on, the
 * three panes stay side by side. Real page, real CSS, real Chromium, invented data.
 *
 *   VITE_MAIL_ANGOSTO_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/mailLectorAngosto.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { BrowserRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import MailBandeja from '../../pages/MailBandeja';
import ComposeWindow from '../../components/mail/ComposeWindow';
import { emptyCompose, useMailComposeStore } from '../../store/mailComposeStore';
import layout from '../../components/AppLayout.module.css';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));

const SHOTS_DIR = import.meta.env.VITE_MAIL_ANGOSTO_SHOTS_DIR;
const ROOT_ID = 'capturas-root';

const MENSAJES = Array.from({ length: 30 }, (_, i) => ({
  id: i + 1, buzon_id: 1, entrante: true, leido: i > 2, de: 'compras@distribuidora-demo.com', de_nombre: 'Laura Gómez', para: ['ventas@example.com'],
  contraparte: 'compras@distribuidora-demo.com', asunto: `Pedido de cotización ${i + 1}`, fecha: '2026-12-14T16:05:00Z',
  extracto: '¿Nos pueden pasar precio y plazo de entrega para 40 unidades?', tiene_adjuntos: i % 5 === 0, vinculo: null,
}));
const TEXTO = 'Hola,\n\n¿Nos pueden pasar precio y plazo de entrega para 40 unidades del router AX3000? Necesitamos factura A y entrega en Rosario.\n\nGracias,\nLaura Gómez';
const CARPETAS = ['INBOX', 'INBOX.Sent', 'INBOX.Archivo', 'INBOX.Proveedores', 'INBOX.spam', 'INBOX.Trash'];

beforeEach(() => {
  vi.clearAllMocks();
  useMailComposeStore.setState(emptyCompose);
  window.history.replaceState(null, '', '/mail');
  api.get.mockImplementation((url) => {
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 128, no_leidos: 3, mensajes: MENSAJES } });
    if (url === '/mail/carpetas')
      return Promise.resolve({ data: CARPETAS.map((nombre) => ({ buzon_id: 1, nombre, delimitador: '.', papelera: nombre.endsWith('Trash'), enviados: nombre.endsWith('Sent'), no_leidos: 0 })) });
    if (url.startsWith('/mail/mensajes/')) {
      const m = MENSAJES[Number(url.split('/').pop()) - 1];
      return Promise.resolve({ data: { ...m, leido: true, cc: [], texto: TEXTO, texto_visible: TEXTO, html: null, adjuntos: [{ indice: 0, nombre: 'pedido-AX3000.pdf', tamano: 86000 }], hilo: [] } });
    }
    return Promise.resolve({ data: [] });
  });
});

const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};
const abrir = () =>
  render(
    <BrowserRouter>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <div className={layout.mainWrapper} data-sidebar-expanded="false" data-sidebar-hidden="true">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            <MailBandeja />
          </main>
        </div>
      </div>
      <ComposeWindow />
    </BrowserRouter>,
  );
const lista = () => document.querySelector('ul[aria-label="Mails"]');
const fila = (n) => page.getByRole('button', { name: new RegExp(`Pedido de cotización ${n}\\b`) });
// What the user sees at the middle of an element, and not only that it is in the document.
const seVe = (el) => {
  const r = el.getBoundingClientRect();
  return r.width > 0 && el.contains(document.elementFromPoint(r.left + r.width / 2, Math.min(r.top + r.height / 2, window.innerHeight - 1)));
};

// Every control of the top bar, whole and on top: both ends of it, not only its middle.
const barraEntera = () => {
  const barra = document.querySelector('header').getBoundingClientRect();
  const controles = [
    page.getByLabelText('Buzón'),
    page.getByLabelText('Buscar', { exact: true }),
    page.getByRole('button', { name: 'Mi firma' }),
    page.getByRole('button', { name: 'Nuevo mail' }),
  ].map((c) => c.element());
  const [, , firma, nuevo] = controles.map((el) => el.getBoundingClientRect().top);
  expect(nuevo).toBe(firma); // the two buttons on one line
  controles.forEach((el) => {
    const c = el.getBoundingClientRect();
    expect(c.left).toBeGreaterThanOrEqual(barra.left);
    expect(c.right).toBeLessThanOrEqual(barra.right);
    expect(c.bottom).toBeLessThanOrEqual(barra.bottom);
    [c.left + 6, c.right - 6].forEach((x) => expect(el.contains(document.elementFromPoint(x, c.top + c.height / 2))).toBe(true));
  });
};

describe.each([
  [360, 740, 'light'],
  [390, 844, 'light'],
  [390, 844, 'dark'],
  [768, 1024, 'light'],
  [1099, 800, 'light'],
])('at %ix%i (%s)', (ancho, alto, theme) => {
  it('the open mail covers the list, and both ways back leave the list as it was', async () => {
    await page.viewport(ancho, alto);
    setTheme(theme);
    abrir();
    await expect.element(fila(1)).toBeVisible();
    barraEntera();
    await shot(`barra-${ancho}-${theme}`);
    await userEvent.click(page.getByRole('checkbox', { name: 'Seleccionar Pedido de cotización 2', exact: true }));
    lista().scrollTop = lista().scrollHeight; // the end, where any change of height would move it
    await shot(`lista-${ancho}-${theme}`);

    await userEvent.click(fila(29));
    const lector = page.getByRole('article');
    await expect.element(lector).toBeVisible();
    const lugar = lista().scrollTop; // the click itself may bring the row fully into view
    expect(lugar).toBeGreaterThan(200);
    const caja = lector.element().getBoundingClientRect();
    expect(caja.width).toBeGreaterThan(ancho * 0.85);
    expect(caja.height).toBeGreaterThan(alto * 0.55);
    expect(lector.element().scrollWidth).toBeLessThanOrEqual(lector.element().clientWidth);
    expect(seVe(lector.element())).toBe(true);
    const asunto = page.getByRole('heading', { name: 'Pedido de cotización 29' }).element().getBoundingClientRect();
    expect(asunto.height).toBeLessThan(40); // one line, whatever the buttons take
    barraEntera();
    await shot(`mail-${ancho}-${theme}`);

    await userEvent.click(page.getByRole('button', { name: 'Volver a la lista' }));
    await expect.element(lector).not.toBeInTheDocument();
    expect(seVe(lista())).toBe(true);
    expect(lista().scrollTop).toBe(lugar);
    await expect.element(page.getByText('1 seleccionado')).toBeVisible();

    await userEvent.click(fila(28));
    await expect.element(lector).toBeVisible();
    const segundo = lista().scrollTop;
    window.history.back();
    await expect.element(lector).not.toBeInTheDocument();
    expect(window.location.pathname).toBe('/mail');
    expect(lista().scrollTop).toBe(segundo);
  });
});

describe.each([
  [360, 740],
  [390, 844],
])('on a phone, %ix%i', (ancho, alto) => {
  it('searching or changing the mailbox with a mail open shows the list, without taking the keyboard away', async () => {
    await page.viewport(ancho, alto);
    setTheme('light');
    abrir();
    const lector = page.getByRole('article');
    const buscar = page.getByLabelText('Buscar', { exact: true });
    await userEvent.click(fila(1));
    await expect.element(lector).toBeVisible();
    await userEvent.click(buscar);
    await userEvent.keyboard('router');
    await expect.element(lector).not.toBeInTheDocument();
    await expect.element(buscar).toHaveValue('router'); // every letter got there
    await expect.element(buscar).toHaveFocus();
    expect(seVe(lista())).toBe(true);
    await userEvent.click(fila(1));
    await expect.element(lector).toBeVisible();
    await userEvent.selectOptions(page.getByLabelText('Buzón'), '1');
    await expect.element(lector).not.toBeInTheDocument();
    expect(window.location.pathname).toBe('/mail');
  });

  it('the menu to link the mail opens inside the screen', async () => {
    await page.viewport(ancho, alto);
    setTheme('light');
    abrir();
    await userEvent.click(fila(1));
    await userEvent.click(page.getByRole('button', { name: 'Vincular', exact: true }));
    const menu = page.getByRole('dialog', { name: /^Vincular/ });
    await expect.element(menu).toBeVisible();
    await shot(`vincular-${ancho}`);
    const c = menu.element().getBoundingClientRect();
    const lector = page.getByRole('article').element().getBoundingClientRect();
    expect(c.left).toBeGreaterThanOrEqual(lector.left);
    expect(c.right).toBeLessThanOrEqual(lector.right);
  });

  it('a mail can be written, given a file and sent', async () => {
    await page.viewport(ancho, alto);
    setTheme('light');
    abrir();
    await expect.element(fila(1)).toBeVisible();
    await userEvent.click(page.getByRole('button', { name: 'Nuevo mail' }));
    const redactar = page.getByRole('form', { name: 'Redactar mail' });
    await expect.element(redactar).toBeVisible();
    await shot(`redactar-${ancho}`);
    const cuerpo = redactar.element().querySelector('[contenteditable="true"]');
    await userEvent.click(cuerpo);
    await userEvent.keyboard('Hola, te paso el precio.');
    expect(cuerpo.textContent).toContain('Hola, te paso el precio.');
    await userEvent.upload(redactar.element().querySelector('input[type="file"]'), new File(['x'], 'lista-de-precios-diciembre-2026-mayorista.pdf'));
    await expect.element(page.getByText(/lista-de-precios/)).toBeVisible();
    await shot(`redactar-adjunto-${ancho}`);
    const caja = redactar.element().getBoundingClientRect();
    expect(caja.width).toBeGreaterThan(ancho * 0.85);
    const zona = cuerpo.closest('[class*="desplazable"]').getBoundingClientRect();
    expect(zona.height).toBeGreaterThan(120); // room to write
    [...redactar.element().querySelectorAll('button, select, input:not([type="file"])')]
      .filter((el) => !el.closest('[class*="desplazable"]'))
      .forEach((el) => {
        const c = el.getBoundingClientRect();
        const nombre = el.getAttribute('aria-label') || el.textContent;
        expect(c.left, nombre).toBeGreaterThanOrEqual(caja.left);
        expect(c.right, nombre).toBeLessThanOrEqual(caja.right);
        expect(c.bottom, nombre).toBeLessThanOrEqual(Math.min(caja.bottom, window.innerHeight));
        expect(el.contains(document.elementFromPoint(c.left + c.width / 2, c.top + c.height / 2)), nombre).toBe(true);
      });
    const [enviar, guardar] = ['Enviar', 'Guardar borrador'].map((name) => page.getByRole('button', { name }).element().getBoundingClientRect());
    expect(guardar.top).toBe(enviar.top);
    expect(redactar.element().scrollWidth).toBeLessThanOrEqual(redactar.element().clientWidth);
    expect(cuerpo.closest('[class*="desplazable"]').scrollWidth).toBeLessThanOrEqual(cuerpo.closest('[class*="desplazable"]').clientWidth);
  });
});

it('at 1366 the mail opens next to the list, with no back button', async () => {
  await page.viewport(1366, 768);
  setTheme('light');
  abrir();
  await expect.element(fila(1)).toBeVisible();
  barraEntera();
  expect(document.querySelector('header').getBoundingClientRect().height).toBe(57); // one line, as always (56 and its border)
  await userEvent.click(fila(1));
  await expect.element(page.getByRole('article')).toBeVisible();
  expect(seVe(lista())).toBe(true);
  await expect.element(page.getByRole('button', { name: 'Volver a la lista' })).not.toBeInTheDocument();
  await userEvent.fill(page.getByLabelText('Buscar', { exact: true }), 'router');
  await new Promise((r) => setTimeout(r, 400));
  await expect.element(page.getByRole('article')).toBeVisible(); // both fit: searching leaves the mail open, as always
  await shot('mail-1366-light');
});
