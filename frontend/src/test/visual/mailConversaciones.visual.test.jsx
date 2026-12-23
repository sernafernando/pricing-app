/**
 * CRM → Mail grouped by conversation (odd/tasks/mail-conversaciones.md): real page next to the real sidebar, real CSS,
 * real Chromium, invented data, at 1366 and 1920 in light and dark, and on a phone. Nothing spills out of its column,
 * replies are indented under the mail they answer, and opening a row or a live arrival leaves the rest in place.
 *
 *   VITE_MAIL_CONV_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/mailConversaciones.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { BrowserRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import MailBandeja from '../../pages/MailBandeja';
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

const sse = vi.hoisted(() => ({ handlers: {} }));
vi.mock('../../hooks/useSSEChannel', () => ({
  useSSEChannel: (channel, handler) => {
    sse.handlers[channel] = handler;
  },
}));

const SHOTS_DIR = import.meta.env.VITE_MAIL_CONV_SHOTS_DIR;
const ROOT_ID = 'capturas-root';
const HOY = new Date();
const hoyA = (h, m) => new Date(HOY.getFullYear(), HOY.getMonth(), HOY.getDate(), h, m).toISOString();

const mail = (id, over) => ({
  id, buzon_id: 1, entrante: true, leido: true, de: 'compras@distribuidora-demo.com', de_nombre: 'Laura Gómez', para: ['ventas@example.com'], cc: [],
  asunto: 'Re: Pedido de cotización: 40 routers AX3000', fecha: hoyA(8 + id, 12), extracto: 'Perfecto, quedamos a la espera.', carpeta: 'INBOX',
  tiene_adjuntos: false, contraparte: 'compras@distribuidora-demo.com', vinculo: null, ...over,
});
const nuestro = { entrante: false, de: 'ventas@example.com', de_nombre: 'Ventas', carpeta: 'INBOX.Sent', para: ['compras@distribuidora-demo.com'] };
const ARBOL = [
  mail(1, { nivel: 0, asunto: 'Pedido de cotización: 40 routers AX3000', tiene_adjuntos: true, extracto: '¿Nos pueden pasar precio y plazo de entrega para 40 unidades del router AX3000?' }),
  mail(2, { ...nuestro, nivel: 1, extracto: 'Hola Laura, te paso precio por las 40 unidades con factura A y entrega en Rosario.' }),
  mail(3, { nivel: 2, extracto: 'Gracias. ¿El plazo es desde la confirmación o desde el pago?' }),
  mail(4, { nivel: 2, de: 'administracion@distribuidora-demo.com', de_nombre: 'Administración Distribuidora Demo', carpeta: 'INBOX.Proveedores', leido: false, extracto: 'Adjunto la constancia de CUIT para la factura.', tiene_adjuntos: true }),
  mail(5, { nivel: 3, leido: false, extracto: 'Confirmamos el pedido. ¿Pueden despacharlo el jueves?' }),
];
const TEXTO = 'Hola,\n\nConfirmamos el pedido de 40 unidades. ¿Pueden despacharlo el jueves?\n\nGracias,\nLaura Gómez';

const conCarpetas = (c) => ({ carpetas: c.ids.map((id) => (c.ids_enviados.includes(id) ? 'INBOX.Sent' : 'INBOX')), ...c });
const conv = (n, over) => conCarpetas({
  clave: `<${n}@x>`, buzon_id: 1, asunto: `Consulta ${n} por notebooks para oficina`, participantes: ['Sofía Pereyra'], solo_enviados: false, cantidad: 1,
  ids_no_leidos: [], fecha: '2026-12-14T16:05:00Z', extracto: 'Somos un estudio de 12 personas y queremos renovar equipos en enero.',
  tiene_adjuntos: false, vinculo: null, ids: [100 + n], ids_enviados: [], coincidencias: [], ...over,
});
const LARGA = conv(0, {
  asunto: 'Pedido de cotización: 40 routers AX3000', participantes: ['Laura Gómez', 'Ventas', 'Administración Distribuidora Demo'], cantidad: 5,
  ids_no_leidos: [4, 5], ids: [1, 2, 3, 4, 5], ids_enviados: [2], fecha: hoyA(13, 12), extracto: ARBOL[4].extracto, tiene_adjuntos: true,
  vinculo: { tipo: 'cliente', id: 1180, nombre: 'Distribuidora Demo SA' },
});
const CONVERSACIONES = [
  LARGA,
  conv(1, { cantidad: 2, ids: [101, 201], ids_enviados: [201], participantes: ['Sofía Pereyra', 'Ventas'], coincidencias: [201] }),
  conv(2, { solo_enviados: true, participantes: ['martin.ruiz@cliente-demo.com'], ids_enviados: [102], asunto: 'Lista de precios diciembre' }),
  ...Array.from({ length: 17 }, (_, i) => conv(i + 3)),
];

const DIRECCIONES = [
  { direccion: 'compras@distribuidora-demo.com', nombre: 'Laura Gómez', mails: 3, propia: false, sugerida: true, vinculo: null },
  { direccion: 'administracion@distribuidora-demo.com', nombre: 'Administración Distribuidora Demo', mails: 1, propia: false, sugerida: false, vinculo: { tipo: 'cliente', id: 7, nombre: 'Otro Cliente SRL' } },
  { direccion: 'compras@example.com', nombre: 'Compras', mails: 1, propia: true, sugerida: false, vinculo: null },
];

let pagina;
beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, '', '/mail');
  pagina = { total: 128, no_leidos: 2, conversaciones: CONVERSACIONES };
  api.put.mockResolvedValue({ data: {} });
  api.post.mockImplementation((url) =>
    Promise.resolve({ data: url === '/mail/acciones/direcciones' ? DIRECCIONES : { ok: [], fallidos: [] } }),
  );
  api.get.mockImplementation((url) => {
    const uno = url.match(/^\/mail\/mensajes\/(\d+)$/);
    if (uno)
      return Promise.resolve({ data: { ...ARBOL.find((m) => m.id === Number(uno[1])), leido: true, texto: `${TEXTO}\n> anterior`, texto_visible: TEXTO, html: null, adjuntos: uno[1] === '4' ? [{ indice: 0, nombre: 'constancia-cuit.pdf', tamano: 122000 }] : [] } });
    if (url.endsWith('/conversacion')) return Promise.resolve({ data: ARBOL });
    if (url === '/mail/preferencias') return Promise.resolve({ data: { agrupar: true } });
    if (url === '/mail/conversaciones') return Promise.resolve({ data: pagina });
    if (url === '/mail/mis-buzones') return Promise.resolve({ data: [{ id: 1, direccion: 'ventas@example.com', nombre: 'Ventas' }] });
    if (url === '/mail/carpetas')
      return Promise.resolve({ data: [['INBOX', false], ['INBOX.Sent', true], ['INBOX.Proveedores', false]].map(([nombre, enviados]) => ({ buzon_id: 1, nombre, delimitador: '.', enviados, papelera: false, no_leidos: 0 })) });
    if (url === '/mail/vincular/clientes') return Promise.resolve({ data: [{ id: 1180, nombre: 'Distribuidora Demo SA' }, ...Array.from({ length: 6 }, (_, i) => ({ id: i, nombre: `Distribuidora ${i} del Litoral SRL` }))] });
    return Promise.resolve({ data: url === '/tipo-cambio/actual' ? null : [] });
  });
});

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

const abrir = (conSidebar = true) =>
  render(
    <BrowserRouter>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        {conSidebar && <Sidebar />}
        <div className={layout.mainWrapper} data-sidebar-expanded={String(conSidebar)} data-sidebar-hidden={String(!conSidebar)}>
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            <MailBandeja />
          </main>
        </div>
      </div>
    </BrowserRouter>,
  );

const lista = () => document.querySelector('ul[aria-label="Mails"]'); // also while a narrow window covers it
const desplegar = async () => {
  await userEvent.click(page.getByRole('button', { name: /^Abrir los 5 mails/ }));
  await expect.element(page.getByText(ARBOL[2].extracto, { exact: true }).first()).toBeVisible();
};
const sinDesborde = () => {
  const ul = lista();
  expect(ul.scrollWidth).toBeLessThanOrEqual(ul.clientWidth);
  const barra = page.getByText('Agrupar por conversación').element().getBoundingClientRect();
  expect(barra.right).toBeLessThanOrEqual(ul.getBoundingClientRect().right);
  const lector = document.querySelector('article');
  if (lector) expect(lector.scrollWidth).toBeLessThanOrEqual(lector.clientWidth);
};

describe.each([
  [1366, 768, 'light'],
  [1366, 768, 'dark'],
  [1920, 1080, 'light'],
  [1920, 1080, 'dark'],
])('Mail by conversation at %ix%i (%s)', (ancho, alto, theme) => {
  it('closed rows, the tree underneath, the conversation in the reader and the bulk texts', async () => {
    await page.viewport(ancho, alto);
    setTheme(theme);
    abrir();
    await expect.element(page.getByText('Pedido de cotización: 40 routers AX3000')).toBeVisible();
    sinDesborde();
    await shot(`01-cerradas-${ancho}-${theme}`);
    await desplegar();
    const izquierda = [...lista().querySelectorAll('li[data-hija] button[data-fila]')].map((b) => Math.round(b.getBoundingClientRect().left));
    expect(izquierda[1]).toBeGreaterThan(izquierda[0]); // an answer sits further in than what it answers
    expect(izquierda[2]).toBe(izquierda[1]);
    expect(izquierda[3]).toBeGreaterThan(izquierda[2]);
    await userEvent.click(lista().querySelector('button[data-fila]'));
    await expect.element(page.getByRole('article')).toHaveTextContent('5 mails');
    sinDesborde();
    await shot(`02-abierta-${ancho}-${theme}`);
    await userEvent.click(page.getByRole('button', { name: /^Cerrar los 5 mails/ }));
    await userEvent.click(page.getByRole('checkbox', { name: /^Seleccionar la conversación Pedido/ }));
    await expect.element(page.getByText('5 mails de 1 conversación')).toBeVisible();
    await userEvent.click(page.getByRole('button', { name: /^Borrar$/ }));
    sinDesborde();
    await shot(`03-borrar-${ancho}-${theme}`);
    await userEvent.click(page.getByRole('button', { name: 'Cancelar', exact: true }));
    await userEvent.click(page.getByRole('button', { name: /Vincular a cliente/ }));
    await expect.element(page.getByRole('checkbox', { name: /compras@distribuidora-demo.com/ })).toBeChecked();
    await userEvent.fill(page.getByLabelText('Buscar cliente'), 'distribuidora');
    await userEvent.click(page.getByRole('button', { name: 'Distribuidora Demo SA', exact: true }));
    await expect.element(page.getByRole('button', { name: 'Vincular 1 dirección a Distribuidora Demo SA' })).toBeEnabled();
    sinDesborde();
    await shot(`06-vincular-${ancho}-${theme}`);
  });
});

it('on a phone the list and the conversation fit the width', async () => {
  await page.viewport(390, 844);
  setTheme('light');
  abrir(false);
  await expect.element(page.getByText('Pedido de cotización: 40 routers AX3000')).toBeVisible();
  await desplegar();
  sinDesborde();
  await shot('04-celular-lista');
  await userEvent.click(lista().querySelector('button[data-fila]'));
  await expect.element(page.getByRole('article')).toBeVisible();
  sinDesborde();
  const lector = page.getByRole('article').element().getBoundingClientRect();
  expect(lector.width).toBeGreaterThan(300);
  expect(lector.height).toBeGreaterThan(400);
  const de = page.getByRole('article').element().querySelector('[data-mail] [class*="conversacionDe"]');
  expect(de.getBoundingClientRect().width).toBeGreaterThan(60); // the sender is still read next to Responder
  await shot('05-celular-lector');
  await userEvent.click(page.getByRole('button', { name: 'Cerrar mail' }));
  await expect.element(page.getByRole('list', { name: 'Mails' })).toBeVisible();
});

// What the user sees at the middle of an element, and not only that it is in the document.
const seVe = (el) => {
  const r = el.getBoundingClientRect();
  return r.width > 0 && el.contains(document.elementFromPoint(r.left + r.width / 2, Math.min(r.top + r.height / 2, window.innerHeight - 1)));
};

it.each([
  [360, 740],
  [390, 844],
  [768, 1024],
  [1099, 800],
])('at %ix%i the open conversation covers the list, and every way back leaves the list as it was', async (ancho, alto) => {
  await page.viewport(ancho, alto);
  setTheme('light');
  abrir(false);
  await expect.element(page.getByText('Pedido de cotización: 40 routers AX3000')).toBeVisible();
  await desplegar();
  await userEvent.click(page.getByRole('checkbox', { name: 'Seleccionar la conversación Consulta 1 por notebooks para oficina' }));
  await expect.element(page.getByText('2 mails de 1 conversación')).toBeVisible();
  const hijas = lista().querySelectorAll('li[data-hija]').length;
  expect(hijas).toBeGreaterThan(0);
  const lector = page.getByRole('article');
  const abrirla = async () => {
    await userEvent.click(page.getByText('Consulta 9 por notebooks para oficina'));
    await expect.element(lector).toBeVisible();
    return lista().scrollTop; // the click itself may bring the row fully into view
  };
  const comoEstaba = async (lugar) => {
    await expect.element(lector).not.toBeInTheDocument();
    expect(seVe(lista())).toBe(true);
    expect(lista().scrollTop).toBe(lugar);
    await expect.element(page.getByText('2 mails de 1 conversación')).toBeVisible();
    expect(lista().querySelectorAll('li[data-hija]').length).toBe(hijas); // still unfolded
    expect(window.location.pathname).toBe('/mail');
  };

  let lugar = await abrirla();
  expect(lugar).toBeGreaterThan(0);
  expect(seVe(lector.element())).toBe(true);
  expect(lector.element().getBoundingClientRect().width).toBeGreaterThan(ancho * 0.85);
  sinDesborde();
  await shot(`07-angosto-${ancho}`);
  await userEvent.click(page.getByRole('button', { name: 'Volver a la lista' }));
  await comoEstaba(lugar);
  await shot(`08-angosto-lista-${ancho}`);
  lugar = await abrirla();
  window.history.back();
  await comoEstaba(lugar);

  await abrirla();
  const buscar = page.getByLabelText('Buscar', { exact: true });
  await userEvent.click(buscar);
  await userEvent.keyboard('router');
  await expect.element(lector).not.toBeInTheDocument();
  await expect.element(buscar).toHaveValue('router');
  await expect.element(buscar).toHaveFocus();
});

it('at 360 both ways of linking fit the screen', async () => {
  await page.viewport(360, 740);
  setTheme('light');
  abrir(false);
  await expect.element(page.getByText('Pedido de cotización: 40 routers AX3000')).toBeVisible();
  const dentro = (el, caja) => {
    const [a, b] = [el, caja].map((x) => x.getBoundingClientRect());
    expect(a.left).toBeGreaterThanOrEqual(b.left);
    expect(a.right).toBeLessThanOrEqual(b.right);
  };
  await userEvent.click(page.getByRole('checkbox', { name: /^Seleccionar la conversación Pedido/ }));
  await userEvent.click(page.getByRole('button', { name: /Vincular a cliente/ }));
  await expect.element(page.getByRole('checkbox', { name: /compras@distribuidora-demo.com/ })).toBeChecked();
  await userEvent.fill(page.getByLabelText('Buscar cliente'), 'distribuidora');
  await userEvent.click(page.getByRole('button', { name: 'Distribuidora Demo SA', exact: true }));
  const confirmar = page.getByRole('button', { name: 'Vincular 1 dirección a Distribuidora Demo SA' });
  await expect.element(confirmar).toBeEnabled();
  await expect.element(page.getByRole('button', { name: /del Litoral/ })).not.toBeInTheDocument();
  confirmar.element().scrollIntoView({ block: 'nearest' });
  await shot('09-vincular-celular');
  expect(document.querySelector('header').parentElement.scrollTop).toBe(0); // the panel scrolls, the page does not
  dentro(confirmar.element(), document.querySelector('header'));
  expect(seVe(confirmar.element())).toBe(true);
  expect(seVe(lista())).toBe(true); // the list is still there under the panel
  await userEvent.click(page.getByRole('button', { name: 'Cancelar selección' }));
  await userEvent.click(lista().querySelector('button[data-fila]'));
  await expect.element(page.getByRole('article')).toHaveTextContent('5 mails');
  page.getByRole('article').element().scrollTop = 0;
  await userEvent.click(page.getByRole('button', { name: 'Vincular', exact: true }));
  const menu = page.getByRole('dialog', { name: /^Vincular/ });
  await expect.element(menu).toBeVisible();
  await shot('10-vincular-lector-celular');
  dentro(menu.element(), document.querySelector('header'));
});

it('a mail arriving live does not move the rows under the user', async () => {
  await page.viewport(1366, 768);
  setTheme('light');
  abrir();
  await expect.element(page.getByText('Pedido de cotización: 40 routers AX3000')).toBeVisible();
  const ul = lista();
  ul.scrollTop = 400;
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  const fila = page.getByText('Consulta 9 por notebooks para oficina').element();
  const antes = fila.getBoundingClientRect().top;
  pagina = { ...pagina, total: 129, conversaciones: [conv(50, { asunto: 'Recién llegado' }), ...CONVERSACIONES] };
  sse.handlers['mail:nuevo']({});
  await expect.element(page.getByText('Recién llegado')).toBeInTheDocument();
  expect(Math.abs(page.getByText('Consulta 9 por notebooks para oficina').element().getBoundingClientRect().top - antes)).toBeLessThanOrEqual(1);
});
