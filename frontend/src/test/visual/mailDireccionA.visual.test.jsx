/**
 * CRM → Mail, direction A (owner 15/12): real page next to the real sidebar, real CSS, real Chromium, invented data,
 * at 1440 in light and dark. Unread reads apart from read (weight and surface), the link popover floats without
 * moving the list or the reader, the composer docks inside the screen, and Admin → Mail keeps its actions cell a
 * table cell so every row border lines up. With `VITE_MAIL_A_SHOTS_DIR` it also takes the PR screenshots.
 *
 *   VITE_MAIL_A_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/mailDireccionA.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { rgba, setTheme } from './visualHelpers';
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

const SHOTS_DIR = import.meta.env.VITE_MAIL_A_SHOTS_DIR;
const ROOT_ID = 'capturas-root';
const HOY = new Date();
const hoyA = (h, m) => new Date(HOY.getFullYear(), HOY.getMonth(), HOY.getDate(), h, m).toISOString();

const BUZONES = [
  { id: 1, direccion: 'ventas@example.com', nombre: 'Ventas', activo: true, tiene_password: true, ultimo_error: null, usuario_ids: [1, 2], rol_ids: [1], imap_host: 'imap.example.com', smtp_host: 'smtp.example.com', usuario: 'ventas@example.com', imap_puerto: 993, smtp_puerto: 465, carpeta_enviados: 'Sent' },
  { id: 2, direccion: 'compras@example.com', nombre: 'Compras', activo: true, tiene_password: true, ultimo_error: 'LOGIN failed', usuario_ids: [3], rol_ids: [], imap_host: 'imap.example.com', smtp_host: 'smtp.example.com', usuario: 'compras@example.com', imap_puerto: 993, smtp_puerto: 465, carpeta_enviados: null },
  { id: 3, direccion: 'postventa@example.com', nombre: 'Postventa', activo: false, tiene_password: false, ultimo_error: null, usuario_ids: [], rol_ids: [2], imap_host: 'imap.example.com', smtp_host: 'smtp.example.com', usuario: 'postventa@example.com', imap_puerto: 993, smtp_puerto: 465, carpeta_enviados: 'Enviados' },
];

const msg = (over) => ({
  id: 1, buzon_id: 1, entrante: true, leido: false, de: 'compras@distribuidora-demo.com', de_nombre: 'Laura Gómez', para: ['ventas@example.com'],
  contraparte: 'compras@distribuidora-demo.com', asunto: 'Pedido de cotización: 40 routers AX3000', fecha: hoyA(12, 41),
  extracto: '¿Nos pueden pasar precio y plazo de entrega para 40 unidades del router AX3000? Necesitamos factura A.',
  tiene_adjuntos: true, vinculo: null, ...over,
});

const MENSAJES = [
  msg(),
  msg({ id: 2, de: 'facturacion@logistica-demo.com', de_nombre: 'Logística Demo', contraparte: 'facturacion@logistica-demo.com', asunto: 'Factura B 0003-00012877 diciembre', extracto: 'Adjuntamos la factura del servicio de retiro de diciembre.', fecha: hoyA(11, 2), vinculo: { tipo: 'proveedor', id: 14, nombre: 'Logística Demo SRL' } }),
  msg({ id: 3, entrante: false, leido: true, de: 'ventas@example.com', de_nombre: 'Ventas', para: ['martin.ruiz@cliente-demo.com'], contraparte: 'martin.ruiz@cliente-demo.com', asunto: 'Re: Garantía monitor 27"', extracto: 'Martín, ya generamos el RMA. Podés acercarlo al depósito de lunes a viernes de 9 a 17.', fecha: hoyA(10, 15), tiene_adjuntos: false, vinculo: { tipo: 'cliente', id: 2201, nombre: 'Martín Ruiz' } }),
  msg({ id: 4, de: 'noreply@marketplace-demo.com', de_nombre: 'Marketplace Demo', contraparte: 'noreply@marketplace-demo.com', asunto: 'Tu reclamo #88213 tiene una novedad', extracto: 'El comprador respondió a tu mensaje. Tenés 48 horas para contestar.', fecha: '2026-12-14T19:30:00Z', tiene_adjuntos: false }),
  msg({ id: 5, leido: true, de: 'sofia@estudio-demo.com', de_nombre: 'Sofía Pereyra', contraparte: 'sofia@estudio-demo.com', asunto: 'Consulta por notebooks para oficina', extracto: 'Somos un estudio de 12 personas y queremos renovar equipos en enero. ¿Tienen cuenta corriente?', fecha: '2026-12-14T16:05:00Z', tiene_adjuntos: false }),
  msg({ id: 6, entrante: false, leido: true, de: 'ventas@example.com', para: ['compras@distribuidora-demo.com'], contraparte: 'compras@distribuidora-demo.com', asunto: 'Lista de precios diciembre', extracto: 'Te paso la lista actualizada con los precios mayoristas de diciembre.', fecha: '2026-12-13T09:20:00Z', vinculo: { tipo: 'cliente', id: 1180, nombre: 'Distribuidora Demo SA' } }),
  msg({ id: 7, leido: true, de: 'pagos@banco-demo.com', de_nombre: 'Banco Demo', contraparte: 'pagos@banco-demo.com', asunto: 'Transferencia recibida', extracto: 'Recibiste una transferencia por $ 1.248.300,00 de Distribuidora Demo SA.', fecha: '2026-12-12T15:47:00Z', tiene_adjuntos: false }),
  msg({ id: 8, leido: true, de: 'gferrari@tecno-demo.com', de_nombre: 'Gustavo Ferrari', contraparte: 'gferrari@tecno-demo.com', asunto: 'Re: Stock de switches 24 bocas', extracto: 'Perfecto, confirmamos las 6 unidades. Pasamos a retirar el jueves.', fecha: '2026-12-11T10:00:00Z', tiene_adjuntos: false, vinculo: { tipo: 'cliente', id: 3001, nombre: 'Tecno Demo SRL' } }),
];

const TEXTO = 'Hola,\n\n¿Nos pueden pasar precio y plazo de entrega para 40 unidades del router AX3000? Necesitamos factura A y entrega en Rosario.\n\nGracias,\nLaura Gómez\nCompras · Distribuidora Demo';
const ABIERTO = {
  ...MENSAJES[0], leido: true, cc: ['administracion@distribuidora-demo.com'], texto: TEXTO, texto_visible: TEXTO, html: null,
  adjuntos: [{ indice: 0, nombre: 'pedido-AX3000.pdf', tamano: 86000 }, { indice: 1, nombre: 'constancia-cuit.pdf', tamano: 122000 }],
  hilo: [{ id: 1, entrante: true, asunto: 'Pedido de cotización: 40 routers AX3000', fecha: hoyA(12, 41) }, { id: 9, entrante: false, asunto: 'Re: Pedido de cotización: 40 routers AX3000', fecha: hoyA(13, 5) }],
};

beforeEach(() => {
  vi.clearAllMocks();
  useMailComposeStore.setState(emptyCompose);
  api.get.mockImplementation((url) => {
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: BUZONES.slice(0, 2) });
    if (url === '/mail/mensajes') return Promise.resolve({ data: { total: 128, no_leidos: 3, mensajes: MENSAJES } });
    if (url.startsWith('/mail/mensajes/')) return Promise.resolve({ data: ABIERTO });
    if (url === '/mail/carpetas')
      return Promise.resolve({ data: [1, 2].map((buzon_id) => ({ buzon_id, nombre: 'INBOX', delimitador: '.', papelera: false, enviados: false, no_leidos: 3 - buzon_id })) });
    if (url === '/mail/vincular/clientes') return Promise.resolve({ data: [{ id: 1180, nombre: 'Distribuidora Demo SA' }, { id: 1181, nombre: 'Distribuidora Demo Norte SRL' }, { id: 1420, nombre: 'Distribuciones Demo del Litoral' }] });
    if (url === '/mail/buzones') return Promise.resolve({ data: BUZONES });
    if (url === '/usuarios') return Promise.resolve({ data: [{ id: 1, nombre: 'Ana Torres' }, { id: 2, nombre: 'Bruno Díaz' }, { id: 3, nombre: 'Carla Méndez' }] });
    if (url === '/roles') return Promise.resolve({ data: [{ id: 1, nombre: 'Ventas' }, { id: 2, nombre: 'Postventa' }] });
    return Promise.resolve({ data: url === '/tipo-cambio/actual' ? null : [] });
  });
});

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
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

const fila = (asunto) => page.getByText(asunto, { exact: true }).element().closest('button[data-leido]');
const tops = () => [...document.querySelectorAll('button[data-leido]')].map((b) => Math.round(b.getBoundingClientRect().top));

describe.each(['light', 'dark'])('Mail, direction A (%s)', (theme) => {
  beforeEach(async () => {
    await page.viewport(1440, 900);
    setTheme(theme);
  });

  it('inbox: unread rows read apart from read ones and Recibidos counts them', async () => {
    renderEn('/mail', <MailBandeja />);
    await expect.element(page.getByText('Pedido de cotización: 40 routers AX3000')).toBeVisible();
    const noLeida = fila('Pedido de cotización: 40 routers AX3000');
    const leida = fila('Consulta por notebooks para oficina');
    const peso = (el) => Number(getComputedStyle(el.querySelector('span[class*="remitente"]')).fontWeight);
    expect(peso(noLeida)).toBeGreaterThanOrEqual(600);
    expect(peso(leida)).toBeLessThanOrEqual(400);
    expect(rgba(getComputedStyle(noLeida).backgroundColor)).not.toEqual(rgba(getComputedStyle(leida).backgroundColor));
    expect(getComputedStyle(noLeida, '::before').width).toBe('3px');
    await expect.element(page.getByLabelText('3 sin leer')).toBeVisible();
    // The three panes sit side by side at 1440.
    const lista = noLeida.closest('ul').getBoundingClientRect();
    expect(lista.width).toBe(400);
    await shot(`despues-01-bandeja-${theme}`);
  });

  it('message: the reader sits next to the list, the link popover floats without moving anything', async () => {
    renderEn('/mail', <MailBandeja />);
    await userEvent.click(page.getByText('Pedido de cotización: 40 routers AX3000', { exact: true }));
    const lector = page.getByRole('article');
    await expect.element(lector).toBeVisible();
    await shot(`despues-02-mensaje-${theme}`);
    const antes = tops();
    const cuerpoAntes = Math.round(lector.element().querySelector('pre').getBoundingClientRect().top);
    await userEvent.click(page.getByRole('button', { name: /^Vincular$/ }));
    await userEvent.type(page.getByLabelText('Buscar cliente'), 'Distrib');
    await expect.element(page.getByRole('button', { name: 'Distribuidora Demo Norte SRL' })).toBeVisible();
    // Sub-pixel rounding aside (1px), nothing moves: the old inline box pushed the mail down by its whole height.
    tops().forEach((top, i) => expect(Math.abs(top - antes[i]), `row ${i}`).toBeLessThanOrEqual(1));
    expect(Math.abs(Math.round(lector.element().querySelector('pre').getBoundingClientRect().top) - cuerpoAntes)).toBeLessThanOrEqual(1);
    const pop = page.getByRole('dialog').element().getBoundingClientRect();
    expect(pop.right).toBeLessThanOrEqual(1440);
    expect(pop.bottom).toBeLessThanOrEqual(900);
    await shot(`despues-03-vincular-${theme}`);
  });

  it('compose: docks bottom-right inside the screen, the reader stays visible', async () => {
    renderEn('/mail', <MailBandeja />);
    await userEvent.click(page.getByText('Pedido de cotización: 40 routers AX3000', { exact: true }));
    await userEvent.click(page.getByRole('button', { name: 'Responder' }));
    const message = page.getByRole('textbox', { name: 'Mensaje', exact: true });
    const reply = 'Hola Laura, te paso precio por 40 unidades del AX3000 con factura A.';
    await userEvent.type(message, reply);
    await expect.element(message).toHaveTextContent(reply);
    const dock = page.getByRole('form', { name: 'Redactar mail' }).element().getBoundingClientRect();
    expect(dock.right).toBeLessThanOrEqual(1440);
    expect(dock.bottom).toBeLessThanOrEqual(900);
    await expect.element(page.getByRole('heading', { name: 'Pedido de cotización: 40 routers AX3000' })).toBeVisible();
    await shot(`despues-04-redactar-${theme}`);
  });

  it('admin: the actions cell stays a table cell and every row border lines up', async () => {
    renderEn('/admin', <Admin />);
    await userEvent.click(page.getByRole('button', { name: /^Mail$/ }));
    await expect.element(page.getByText('compras@example.com')).toBeVisible();
    for (const tr of document.querySelectorAll('tbody tr')) {
      const fondos = [...tr.children].map((td) => Math.round(td.getBoundingClientRect().bottom));
      expect(new Set(fondos).size, tr.textContent).toBe(1);
      expect(getComputedStyle(tr.lastElementChild).display).toBe('table-cell');
    }
    await shot(`despues-05-admin-buzones-${theme}`);
    await userEvent.click(page.getByRole('button', { name: 'Asignar compras@example.com' }));
    await expect.element(page.getByRole('complementary', { name: 'Quién ve compras@example.com' })).toBeVisible();
    await shot(`despues-06-admin-asignar-${theme}`);
  });
});
