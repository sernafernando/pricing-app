/**
 * Sell in / Sell out, ML Ads, WhatsApp and Ventas ML on a phone (tablas-celular): the page never gets wider than the
 * screen, every table slides to its last column with the name of the row pinned, a tap opens the row whole, and what
 * is left of the filters can be used. Real pages and CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularSellInAdsWhatsapp.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { llegaAlFinal, nadaCortado, quieto, seToca, sinAnchoDeMas } from './celularHelpers';
import api from '../../services/api';
import SellIn from '../../pages/SellIn';
import MlAds from '../../pages/MlAds';
import VentasML from '../../pages/VentasML';
import WhatsappBandeja from '../../pages/WhatsappBandeja';
import { CARGAS_PENDIENTES, COBRANZA_FONDO, KPIS_COBRANZA, TACTICAL_BPS, TACTICAL_REBATE, pagina } from '../../components/tacticals/tacticalsFixtures';
import { DISPLAY_REPORT } from '../fixtures/mlAdsDisplay';
import { KPI_RESPONSE, SALES_RESPONSE } from './ventasMlFixtures';

const tienePermiso = () => true;
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ permisos: [], tienePermiso, tieneAlgunPermiso: tienePermiso, cargandoPermisos: false }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const LARGO = 'Router inventado de doble banda con antenas externas';
const COMPRA = { id: 1, item_id: 1, codigo: '7790000000010', descripcion: LARGO, factura: 'A-0001-00001234', fecha: '2026-12-10', cantidad: 12, precio: '900', precio_factura: '900', moneda: 'ARS', moneda_factura: 'ARS', referencia: '90000', fuente_ref: 'costo_lista', ratio: '0.01', estado: 'pendiente', nota: null };
const GRUPO = { id: 1, nombre: 'Grupo inventado de notebooks', descripcion: 'Descripción inventada', filtros: [], productos: 1280, campanas: [{ id: 1, nombre: 'Campaña inventada de diciembre', estado: 'activa' }] };
const APORTE = { id: 1, advertiser_id: 25713, campaign_id: 351204887, campaign_name: 'Campaña inventada de routers', brand: 'Marca inventada de nombre muy largo para el selector', channel: 'product_ads', kind: 'fixed_amount', value: 1150000, settlement: 'full', date_from: '2026-12-01', date_to: '2026-12-31', covered: 1150000, loaded_by: 'Persona Inventada', loaded_at: '2026-12-01T09:00:00' };
const CAMPANIA = { advertiser_id: 25713, advertiser_name: 'Computación Integral Inventada de San Martín SA', campaign_id: 351204887, name: 'Campaña inventada de routers', status: 'active', cost: 1980000, contribution: 1150000, contributions: [APORTE] };
const CUPON = { campaign_id: 1, ml_id: 'C-MLA1', seller_id: 111, tienda: 'TP-Link', name: 'Cupón inventado de recompra', status: 'started', start_date: '2026-12-03T03:00:00Z', finish_date: '2027-01-01T02:59:59Z', percentage: 15, min_purchase: 164889, max_discount: 30000, gross: 19368372.22, units: 241, our_orders: 176, our_amount: 2271074.85, roi: 8.53, ml_consumed: 2275932, ml_used_coupons: 179, aportes: 227107.49, net_amount: 2043967.36 };
const CIFRAS = { amount: 2271074.85, orders: 176, units: 241, gross: 19368372.22 };
const CUPONES = {
  synced_at: '2026-12-21T14:26:00Z',
  campaigns: [CUPON],
  sections: [{ tienda: 'TP-Link', rows: [{ kind: 'campaign', campaign_id: 1, ...CIFRAS }, { kind: 'pagado_ml', campaign_id: null, ...CIFRAS }], total: { kind: 'total', campaign_id: null, ...CIFRAS } }],
  pending: [{ order_id: 2000001, detail_index: 0, item_index: 0, item_id: 'MLA0', sold_at: '2026-12-06T15:00:00Z', amount_seller: 30000, how: 'oldest', campaign_id: 1, candidates: [1] }],
};
const LINEAS = Array.from({ length: 8 }, (_, i) => ({ phone_id: i + 1, linea: `Línea inventada ${i + 1}` }));
const CHAT = { chat_id: 1, telefono: '5491100000142', nombre: 'Persona Inventada', phone_id: 1, linea: 'Línea inventada 1', estado: 'vinculado', volvio_a_escribir: false, ultimo_mensaje: '2026-12-09T13:42:00Z', sin_responder_desde: null, ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen la cámara en stock?', tiene_media: false, eliminado: false }, cust_id: 100, cliente: 'Cliente Inventado SRL', vendedor: { sm_id: 30, nombre: 'Otra Persona', fuente: 'gbp' } };

const RESPUESTAS = [
  [/^\/tacticals\/cargas-pendientes$/, pagina(CARGAS_PENDIENTES)],
  [/^\/tacticals$/, { ...pagina([{ ...TACTICAL_BPS, cobranza: { ...COBRANZA_FONDO, verificado: false } }, TACTICAL_REBATE]), kpis: KPIS_COBRANZA, pendientes_aprobacion: 4 }],
  [/sospechosas\/resumen$/, { pendientes: 3 }],
  [/sospechosas$/, [COMPRA, { ...COMPRA, id: 2 }]],
  [/grupos/, [GRUPO, { ...GRUPO, id: 2 }]],
  [/^\/ml-ads\/display$/, DISPLAY_REPORT],
  [/^\/ml-ads\/cupones$/, { amount_seller: 2271074.85, amount_total: 4284500.55, ventas: 176, unidades: 241, grupos: [{ key: 'a', label: 'CUPON-INVENTADO-LARGO', ...{ amount_seller: 2271074.85, amount_total: 4284500.55, ventas: 176, unidades: 241 } }] }],
  [/^\/ml-ads\/cupones\/campanias|^\/ml-ads\/cupones\/campa/, CUPONES],
  [/^\/ml-ads\/contributions$/, { contributions: [APORTE], totals: { covered: 1150000, spend: 1980000, no_campaign_cost: 0 } }],
  [/^\/ml-ads\/campaigns/, { campaigns: [CAMPANIA, { ...CAMPANIA, campaign_id: 2, contributions: [] }] }],
  [/^\/ml-ventas-ops\/sales\/kpis$/, KPI_RESPONSE],
  [/^\/ml-ventas-ops\/sales\/sync-status$/, { last_synced_at: '2026-12-23T10:00:00Z' }],
  [/^\/ml-ventas-ops\/sales$/, SALES_RESPONSE],
  [/^\/whatsapp\/chats$/, { items: [CHAT], total: 1, conteos: { todos: 1, mios: 1, sin_responder: 0, por_vincular: 0, internos: 0 }, lineas: LINEAS, carpetas: [] }],
  [/^\/whatsapp\/carpetas$/, Array.from({ length: 8 }, (_, i) => ({ id: i + 1, nombre: `Carpeta inventada de nombre largo ${i + 1}`, orden: i }))],
  [/^\/whatsapp\/etiquetas$/, Array.from({ length: 4 }, (_, i) => ({ id: i + 1, nombre: `Etiqueta inventada ${i + 1}`, color: 'azul', global: i > 1 }))],
  [/^\/(usuarios\/pms|marcas|sell-in|productos)/, []],
];

beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  // No request leaves the browser: whatever the page asks for, through any helper of services/api, is answered here.
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    const data = RESPUESTAS.find(([patron]) => patron.test(ruta))?.[1] ?? {};
    return { data: structuredClone(data), status: 200, statusText: 'OK', headers: {}, config };
  };
});

const tablas = () => [...document.querySelectorAll('table')].filter((t) => !t.closest('td'));
const conDatos = () => tablas().filter((t) => t.querySelector('tbody tr > td:not([colspan])'));

describe.each([
  [360, 640, 'dark'],
  [390, 844, 'light'],
])('phone %ix%i %s', (ancho, alto, theme) => {
  const abrir = async (ui, ruta = '/') => {
    await page.viewport(ancho, alto);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    return render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={[ruta]}>{ui}</MemoryRouter>
      </QueryClientProvider>,
    );
  };
  const foto = (nombre) => shot(`${nombre}-${ancho}`);
  /** Every table of the page: its last column is reached with the row's name still there, and the name leaves room. */
  const revisarTablas = async (nombre, columnas) => {
    await expect.poll(() => conDatos().length).toBe(columnas.length);
    await quieto();
    sinAnchoDeMas();
    await foto(nombre);
    for (const [i, columna] of columnas.entries()) {
      const tabla = conDatos()[i];
      // Nothing of a cell runs over the next one.
      tabla.querySelectorAll('tbody tr:first-of-type > td:not([colspan])').forEach((td) => expect(td.scrollWidth, td.textContent).toBeLessThanOrEqual(td.clientWidth + 1));
      llegaAlFinal(columna, tabla);
      sinAnchoDeMas();
      await foto(`${nombre}-tabla${i}`);
    }
  };
  /** A tap on the first plain cell of the row opens it whole, inside the screen. */
  const abrirFila = async (screen, fila, nombre) => {
    [...fila.children].find((td) => !td.querySelector('button, input')).click();
    const ficha = screen.getByRole('dialog');
    await expect.element(ficha).toBeVisible();
    await quieto();
    nadaCortado(ficha.element());
    await foto(nombre);
    return ficha;
  };

  it('Sell in / Sell out, Tacticals', async () => {
    const screen = await abrir(<SellIn />, '/sell-in');
    await revisarTablas('sellin', ['Nombre']);
    // The list starts within the first screen and a half: the filters are in a sheet.
    window.scrollTo(0, 0);
    await screen.getByRole('button', { name: /^Filtros/ }).click();
    const filtros = screen.getByRole('dialog', { name: 'Filtros' });
    await expect.element(filtros).toBeVisible();
    await quieto();
    nadaCortado(filtros.element());
    await foto('sellin-filtros');
    for (const nombre of ['Pendientes de cobro', 'Cobrados', 'Sell out']) {
      const boton = filtros.getByRole('button', { name: nombre, exact: true }).element();
      boton.scrollIntoView({ block: 'center' });
      seToca(boton);
    }
    await filtros.getByRole('button', { name: 'Sell out', exact: true }).click();
    // Under 16px an iPhone zooms the page when a field takes the focus.
    document.querySelectorAll('input:not([type="checkbox"]), select').forEach((c) => expect(parseFloat(getComputedStyle(c).fontSize)).toBeGreaterThanOrEqual(16));
    await filtros.getByRole('button', { name: /^Ver \d+ tacticals/ }).click();
    await expect.element(screen.getByRole('dialog')).not.toBeInTheDocument();
    await expect.element(screen.getByRole('button', { name: /^Filtros\s*1$/ })).toBeVisible();

    // A product typed right before closing the sheet still filters.
    await screen.getByRole('button', { name: /^Filtros/ }).click();
    const producto = filtros.getByPlaceholder('Buscar por código o descripción').element();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(producto, 'mochila');
    producto.dispatchEvent(new Event('input', { bubbles: true }));
    filtros.getByRole('button', { name: /^Ver .*tacticals/ }).element().click();
    await expect.element(screen.getByRole('button', { name: /^Filtros\s*2$/ })).toBeVisible();
    await expect.poll(() => conDatos().length).toBe(1);

    const ficha = await abrirFila(screen, document.querySelector('tbody tr'), 'sellin-fila');
    // The payment's check reads by its name, never as a "No" beside "Cobrado".
    await expect.element(ficha.getByText(/Verificado: No/)).toBeVisible();
    document.querySelector('tbody tr').scrollIntoView({ block: 'end' });
    await ficha.getByRole('button', { name: /^Acciones de / }).click();
    const menu = screen.getByRole('menu');
    await expect.element(menu).toBeVisible();
    menu.element().querySelectorAll('button').forEach(seToca);
    await foto('sellin-menu');
    document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));

    // The open lines stay on screen while the table slides, and their own table reaches its last column.
    document.querySelector('[aria-label^="Ver las líneas"]').click();
    await expect.element(screen.getByText(/Líneas del tactical/)).toBeVisible();
    const caja = tablas()[0].parentElement;
    caja.scrollLeft = 300;
    await quieto();
    const lineas = document.querySelector('td table');
    lineas.scrollIntoView({ block: 'center' });
    expect(lineas.parentElement.getBoundingClientRect().left).toBeGreaterThanOrEqual(0);
    expect(lineas.parentElement.getBoundingClientRect().right).toBeLessThanOrEqual(ancho);
    llegaAlFinal('Qué incluye', lineas);
    await foto('sellin-lineas');
    // One sheet, the line's: not the tactical's too.
    lineas.querySelector('tbody td:nth-child(2)').click();
    await expect.element(screen.getByRole('dialog')).toBeVisible();
    expect(document.querySelectorAll('[role="dialog"]').length).toBe(1);
    await expect.element(screen.getByRole('dialog').getByText('Tope unidades')).toBeVisible();
  });

  it('Sell in / Sell out, loads waiting for approval', async () => {
    const screen = await abrir(<SellIn />, '/sell-in');
    await expect.poll(() => conDatos().length).toBe(1);
    await screen.getByRole('button', { name: '4 pendientes de aprobación' }).click();
    await revisarTablas('sellin-pendientes', ['Nombre', 'Nombre']);
  });

  it.each([
    ['revision', 'Producto'],
    ['grupos', 'Grupo'],
  ])('Sell in / Sell out, %s', async (tab, columna) => {
    const screen = await abrir(<SellIn />, `/sell-in?tab=${tab}`);
    await revisarTablas(`sellin-${tab}`, [columna]);
    const elegida = document.querySelector('[role="tab"][aria-selected="true"]');
    elegida.scrollIntoView();
    seToca(elegida);
    await abrirFila(screen, document.querySelector('tbody tr'), `sellin-${tab}-fila`);
  });

  it.each([
    ['aportes', ['Campaña']],
    ['display', ['Campaña']],
    ['cupones', ['Cupón', 'Campaña', 'Orden']],
  ])('ML Ads, %s', async (tab, columnas) => {
    const screen = await abrir(<MlAds />, `/ml-ads-aportes?tab=${tab}`);
    await revisarTablas(`ads-${tab}`, columnas);
    window.scrollTo(0, 0);
    document.querySelectorAll('input[type="date"]').forEach((c) => {
      c.scrollIntoView({ block: 'center' });
      seToca(c);
    });
    // No figure runs out of its card.
    document.querySelectorAll('[class*="_kpi_"]').forEach((k) => expect(k.scrollWidth, k.textContent).toBeLessThanOrEqual(k.clientWidth));
    // What the name's column holds stays inside it.
    document.querySelectorAll('tbody tr > td:first-child:not([colspan])').forEach((td) => expect(td.scrollWidth, td.textContent).toBeLessThanOrEqual(td.clientWidth + 1));
    await abrirFila(screen, conDatos().at(tab === 'cupones' ? 1 : 0).querySelector('tbody tr:has(td:not([colspan]))'), `ads-${tab}-fila`);
  });

  it('ML Ads: the tabs slide to the chosen one', async () => {
    const screen = await abrir(<MlAds />, '/ml-ads-aportes?tab=display');
    await expect.poll(() => conDatos().length).toBe(1);
    const cupones = screen.getByRole('tab', { name: 'Cupones' }).element();
    cupones.scrollIntoView();
    seToca(cupones);
  });

  it('ML Ads, Aportes: by aporte', async () => {
    const screen = await abrir(<MlAds />, '/ml-ads-aportes');
    await expect.poll(() => conDatos().length).toBe(1);
    await screen.getByRole('button', { name: 'Por aporte' }).click();
    await expect.element(screen.getByRole('table', { name: 'Aportes del período' })).toBeVisible();
    await revisarTablas('ads-por-aporte', ['Marca']);
  });

  it('ML Ads: the whole Agregar aporte window can be used', async () => {
    const screen = await abrir(<MlAds />, '/ml-ads-aportes');
    await screen.getByRole('button', { name: 'Agregar aporte', exact: true }).first().click();
    await expect.poll(() => document.querySelector('.modal-overlay-tesla')).not.toBeNull();
    await quieto();
    nadaCortado(document.querySelector('.modal-overlay-tesla'));
    await foto('ads-agregar');
  });

  it('ML Ads, Display: the daily trend of a campaign fits', async () => {
    const screen = await abrir(<MlAds />, '/ml-ads-aportes?tab=display');
    await expect.poll(() => conDatos().length).toBe(1);
    document.querySelector('[aria-label^="Ver tendencia"]').click();
    const tendencia = screen.getByRole('region', { name: /^Tendencia diaria/ });
    await expect.element(tendencia).toBeVisible();
    conDatos()[0].parentElement.scrollLeft = 300;
    await quieto();
    const r = tendencia.element().getBoundingClientRect();
    expect(r.left).toBeGreaterThanOrEqual(0);
    expect(r.right).toBeLessThanOrEqual(ancho);
    tendencia.element().scrollIntoView({ block: 'center' });
    await foto('ads-tendencia');
  });

  it('ML Ads, Cupones: the row paid by ML opens its sales and nothing else', async () => {
    await abrir(<MlAds />, '/ml-ads-aportes?tab=cupones');
    await expect.poll(() => conDatos().length).toBe(3);
    [...document.querySelectorAll('tbody tr')].find((tr) => /pagado por ML/.test(tr.textContent)).children[2].click();
    await expect.poll(() => document.querySelectorAll('.modal-overlay-tesla').length).toBe(1);
    await quieto();
    // The window of its sales, and no sheet of the row over it.
    expect(document.querySelector('[class*="_sheet_"]')).toBeNull();
  });

  it('WhatsApp: eight lines slide in their bar, and the folders window reaches its last button', async () => {
    const screen = await abrir(
      // The app's margin around every page, which the inbox cancels to reach the edges.
      <div style={{ padding: 16 }}>
        <WhatsappBandeja />
      </div>,
      '/whatsapp',
    );
    await expect.element(screen.getByText('Cliente Inventado SRL').first()).toBeVisible();
    await quieto();
    sinAnchoDeMas();
    await foto('wa');
    const ultima = screen.getByRole('tab', { name: 'Todas' }).element();
    ultima.scrollIntoView();
    seToca(ultima);
    ultima.click();
    sinAnchoDeMas();
    document.querySelectorAll('input:not([type="checkbox"]), select').forEach((c) => expect(parseFloat(getComputedStyle(c).fontSize)).toBeGreaterThanOrEqual(16));

    await screen.getByRole('button', { name: /Carpetas y etiquetas/ }).click();
    await expect.element(screen.getByRole('heading', { name: 'Carpetas y etiquetas' })).toBeVisible();
    await quieto();
    seToca(screen.getByRole('button', { name: /Cerrar modal/ }).element());
    nadaCortado(document.querySelector('.modal-overlay-tesla'));
    await foto('wa-carpetas');
    await screen.getByRole('textbox', { name: 'Nueva etiqueta' }).fill('Etiqueta nueva');
    const crear = screen.getByRole('button', { name: 'Crear etiqueta' }).element();
    crear.scrollIntoView({ block: 'center' });
    seToca(crear);
    await foto('wa-carpetas-final');
  });

  it('Ventas ML: the header fits, the filters are in a sheet and the sales can be read', async () => {
    const screen = await abrir(<VentasML />, '/ml-ventas-listado');
    await expect.poll(() => document.body.textContent.includes('Impresora Multifunción Epson')).toBe(true);
    await quieto();
    sinAnchoDeMas();
    [...document.querySelectorAll('[class*="_headerActions_"] button')].forEach(seToca);
    await foto('ventas');
    // No total is cut.
    const totales = [...document.querySelectorAll('[class*="_cards_"] [class*="_value_"]')];
    expect(totales.length).toBeGreaterThan(4);
    totales.forEach((v) => expect(v.scrollWidth, v.textContent).toBeLessThanOrEqual(v.clientWidth + 1));
    // The filters no longer push the first sale screens below.
    await screen.getByRole('button', { name: /^Filtros/ }).click();
    const filtros = screen.getByRole('dialog', { name: 'Filtros' });
    await expect.element(filtros).toBeVisible();
    await quieto();
    nadaCortado(filtros.element());
    await foto('ventas-filtros');
    // A product list opens whole inside the sheet.
    const marca = filtros.getByRole('button', { name: /^Marca/ });
    await marca.click();
    const lista = document.querySelector('[class*="_dropdown_"]').getBoundingClientRect();
    expect(lista.left).toBeGreaterThanOrEqual(0);
    expect(lista.right).toBeLessThanOrEqual(ancho);
    await foto('ventas-marca');
    await marca.click();
    await filtros.getByRole('button', { name: /^Cancelada/ }).click();
    await filtros.getByRole('button', { name: /^Ver .*ventas?$/ }).click();
    await expect.element(screen.getByRole('dialog')).not.toBeInTheDocument();
    await expect.element(screen.getByRole('button', { name: /^Filtros\s*1$/ })).toBeVisible();
    await expect.poll(() => document.querySelectorAll('tbody tr').length).toBeGreaterThan(1);

    // Every column is wide enough for its title and figures, and the last one is reachable with the product in view.
    const tabla = document.querySelector('table');
    tabla.querySelectorAll('thead th').forEach((th) => expect(th.scrollWidth, th.textContent).toBeLessThanOrEqual(th.clientWidth + 1));
    tabla.querySelectorAll('tbody tr:first-of-type > td').forEach((td) => expect(td.scrollWidth, td.textContent).toBeLessThanOrEqual(td.clientWidth + 1));
    llegaAlFinal('Producto', tabla);
    tabla.scrollIntoView();
    await foto('ventas-tabla');
  });
});
