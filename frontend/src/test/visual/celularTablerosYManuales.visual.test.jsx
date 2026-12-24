/**
 * The pages that slid whole sideways on a phone (tablas-celular, phones 10): Config Operaciones, Cuentas Corrientes,
 * Etapas, Dashboard TP-Link, Notificaciones, Novedades, Sub-PMs, Mercado, Ayuda, Sueldos, Gestión PM and the stats test
 * page. Each one fits the screen in all its tabs; its tables slide under the column that names the row. Real pages and
 * CSS, real Chromium; the data is invented (`celularTablerosYManualesDatos.json`, `mercado*Fixtures.js`).
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularTablerosYManuales.visual.test.jsx
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { llegaAlFinal, nadaCortado, quieto, sinAnchoDeMas } from './celularHelpers';
import DATOS from './celularTablerosYManualesDatos.json';
import { MERCADO_HEX_S } from '../../components/mercado/mercadoFixtures';
import { CATEGORIAS_ROUTER, RANKING_ROUTERS } from '../../components/mercado/mercadoCategoriasFixtures';
import api from '../../services/api';
import Ayuda from '../../pages/Ayuda';
import ConfigOperaciones from '../../pages/ConfigOperaciones';
import CrmEtapas from '../../pages/CrmEtapas';
import CuentasCorrientes from '../../pages/CuentasCorrientes';
import DashboardTPLink from '../../pages/DashboardTPLink';
import GestionPM from '../../pages/GestionPM';
import Mercado from '../../pages/Mercado';
import MisSubPMs from '../../pages/MisSubPMs';
import Notificaciones from '../../pages/Notificaciones';
import Novedades from '../../pages/Novedades';
import RRHHSueldos from '../../pages/RRHHSueldos';
import TestStatsDinamicos from '../../pages/TestStatsDinamicos';

const tienePermiso = () => true;
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ permisos: [], tienePermiso, tieneAlgunPermiso: tienePermiso, cargandoPermisos: false }) }));
vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ subscribe: () => () => {}, subscribeOpen: () => () => {}, isDegraded: () => false, connected: false }) }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const RESPUESTAS = [
  [/^\/nubimetrics\/mercado$/, MERCADO_HEX_S],
  [/^\/nubimetrics\/categorias$/, CATEGORIAS_ROUTER],
  [/^\/nubimetrics\/categorias\/.*\/ranking$/, RANKING_ROUTERS],
];

/** Whatever the page writes: opening, sliding and tapping a row must leave it empty. */
let escrituras;
beforeEach(() => {
  escrituras = [];
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    if (config.method !== 'get') escrituras.push(`${config.method} ${ruta}`);
    const data = RESPUESTAS.find(([patron]) => patron.test(ruta))?.[1] ?? DATOS[ruta] ?? [];
    return { data: structuredClone(data), status: 200, statusText: 'OK', headers: {}, config };
  };
});
afterEach(() => vi.restoreAllMocks());

const conDatos = () => [...document.querySelectorAll('table')].filter((t) => t.querySelector('tbody tr > td:not([colspan])') && t.offsetWidth);

describe.each([
  [360, 640, 'dark'],
  [390, 844, 'light'],
])('phone %ix%i %s', (ancho, alto, theme) => {
  let screen;
  const abrir = async (ui) => {
    await page.viewport(ancho, alto);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    screen = await render(<MemoryRouter>{ui}</MemoryRouter>);
  };
  /** `element`: a page too long for one capture. */
  const foto = async (nombre, element) => {
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${nombre}-${ancho}.png`, ...(element && { element }) });
  };
  const toca = async (nombre, { rol = 'button', exact } = {}) => {
    const el = screen.getByRole(rol, { name: nombre, exact }).first();
    await expect.element(el).toBeVisible();
    el.element().click();
  };
  /** Nothing widens the page, and no field, text or button is cut inside it. */
  const entra = async (nombre, parte) => {
    await quieto();
    await foto(nombre, parte && document.querySelector(parte));
    sinAnchoDeMas();
    nadaCortado(document.body);
  };
  /** Each table reaches its last column with the name of the row in sight. `columnas`: the header of each one. */
  const tablas = async (nombre, columnas) => {
    await expect.poll(() => conDatos().length, { timeout: 4000 }).toBe(columnas.length);
    await entra(nombre);
    columnas.forEach((columna, i) => llegaAlFinal(columna, conDatos()[i]));
    await foto(`${nombre}-final`);
  };
  /** A tap on the row's name opens it whole. */
  const abreFila = async (nombre, columna, textos) => {
    const tabla = conDatos()[0];
    tabla.parentElement.scrollLeft = 0;
    tabla.querySelector(`tbody tr > :nth-child(${columna})`).click();
    await expect.poll(() => document.querySelector('[role="dialog"] dl')).not.toBeNull();
    await quieto();
    await foto(nombre);
    for (const texto of textos) expect(document.querySelector('[role="dialog"]:has(dl)').textContent).toContain(texto);
    expect(escrituras).toEqual([]);
    await toca('Cerrar', { exact: true });
  };

  it('Config Operaciones: every tab, and its windows', async () => {
    await abrir(<ConfigOperaciones />);
    await tablas('config-operadores', ['Nombre', 'Tab']);
    await toca('Costos Envío');
    await tablas('config-costos', ['Logística']);
    // The whole date, year included: a date field hides what does not fit, and says so in no scrollWidth.
    for (const fecha of document.querySelectorAll('table input[type="date"]')) {
      const libre = fecha.cloneNode();
      libre.style.cssText = 'position:absolute;width:auto;min-width:0;max-width:none';
      fecha.after(libre);
      expect(fecha.offsetWidth).toBeGreaterThanOrEqual(libre.offsetWidth);
      libre.remove();
    }
    const costos = [...conDatos()[0].querySelectorAll('input[type="number"]')].map((i) => i.value);
    await toca('Logísticas');
    await tablas('config-logisticas', ['Nombre']);
    await toca(/Editar/);
    await entra('config-logistica-editar');
    const ventana = document.querySelector('[class*="_modalContent_"]').getBoundingClientRect();
    expect([ventana.left >= 0, ventana.right <= ancho, ventana.top >= 0, ventana.bottom <= alto]).toEqual([true, true, true, true]);
    await toca('Cancelar');
    await toca('Transportes');
    await tablas('config-transportes', ['Nombre']);
    await abreFila('config-transporte-fila', 2, ['30-70000000-1', 'Av. San Martín 1200, Piso 3 Depto B']);
    await toca(/Editar/);
    await entra('config-transporte-editar');
    await toca('Cancelar');
    await toca('Tamaños de bulto');
    await entra('config-tamanos');
    // Sliding the shipping costs changed none.
    await toca('Costos Envío');
    await expect.poll(() => conDatos().length).toBe(1);
    expect([...conDatos()[0].querySelectorAll('input[type="number"]')].map((i) => i.value)).toEqual(costos);
    expect(escrituras).toEqual([]);
  });

  it('Cuentas Corrientes: figures whole, table under the name, both tabs', async () => {
    await abrir(<CuentasCorrientes />);
    await tablas('cuentas', ['Proveedor']);
    await abreFila('cuentas-fila', 3, ['Laura Gómez', '1.284.500,55']);
    await toca('Clientes');
    await tablas('cuentas-clientes', ['Cliente']);
  });

  it('Etapas: the name stays while its fields slide', async () => {
    await abrir(<CrmEtapas />);
    await tablas('etapas', ['Nombre']);
    expect(escrituras).toEqual([]);
  });

  it('Dashboard TP-Link: its three tabs', async () => {
    await abrir(<DashboardTPLink />);
    await tablas('tplink', ['Descripción', 'Descripción']);
    await toca(/Detalle de Operaciones/);
    await tablas('tplink-operaciones', ['Producto']);
    await toca('Stock', { exact: true });
    await tablas('tplink-stock', ['Descripción']);
  });

  it('Notificaciones: filters one under the other, a group open and the flat list', async () => {
    await abrir(<Notificaciones />);
    await expect.poll(() => document.querySelector('[data-testid="notif-grupo"]')).not.toBeNull();
    await entra('notificaciones');
    // A chat notice is a link: its whole text, inside the screen.
    const chat = () => screen.getByRole('link', { name: /te mencionó en la venta 5012/ }).element();
    const entera = () => {
      expect(chat().getAttribute('href')).toBe('/ventas-fuera-pedidos?venta=5012');
      expect(chat().scrollWidth).toBeLessThanOrEqual(chat().clientWidth + 1);
      expect(chat().getBoundingClientRect().right).toBeLessThanOrEqual(ancho);
    };
    entera();
    chat().scrollIntoView({ block: 'center' });
    await foto('notificaciones-chat');
    document.querySelector('[class*="_grupoHeader_"]').click();
    await expect.element(screen.getByRole('button', { name: /Resuelta/ })).toBeVisible();
    await entra('notificaciones-grupo');
    await toca(/Agrupar por/, { rol: 'checkbox' });
    await expect.poll(() => document.querySelectorAll('[class*="_notifCard_"], [class*="_notifItem_"]').length).toBeGreaterThan(0);
    await expect.element(screen.getByRole('link', { name: /te mencionó en la venta 5012/ })).toBeVisible();
    await entra('notificaciones-lista');
    entera();
    // The date does not squeeze the text beside it.
    expect(chat().clientWidth).toBeGreaterThan(ancho / 2);
    chat().scrollIntoView({ block: 'center' });
    await foto('notificaciones-lista-chat');
  });

  it('Novedades and Ayuda: the whole text, whatever an entry carries', async () => {
    await abrir(<Novedades />);
    await entra('novedades', 'article');
    // Sideways, the date, the dot and the card stay in one row.
    await page.viewport(700, 400);
    await quieto();
    const [fecha, punto, tarjeta] = document.querySelector('article').children;
    expect(getComputedStyle(punto).display).not.toBe('none');
    expect(tarjeta.getBoundingClientRect().left).toBeGreaterThan(fecha.getBoundingClientRect().right);
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(700);
    await page.viewport(ancho, alto);
    await screen.unmount();
    await abrir(<Ayuda />);
    await entra('ayuda', 'article:nth-of-type(2)');
  });

  it('Sub-PMs: by user and by brand', async () => {
    await abrir(<MisSubPMs />);
    await expect.element(screen.getByText('Martín Pereyra').first()).toBeVisible();
    await entra('subpms');
    screen.getByText('Martín Pereyra').first().element().click();
    await expect.element(screen.getByRole('button', { name: 'Expandir todo' })).toBeVisible();
    await toca('Expandir todo');
    await entra('subpms-usuario');
    await toca('Por marca / par');
    await entra('subpms-marca');
    expect(escrituras).toEqual([]);
  });

  it('Mercado: a product, a category and its ranking', async () => {
    await abrir(<Mercado />);
    await expect.element(screen.getByRole('table', { name: 'Pedidos de los últimos 7 días' })).toBeInTheDocument();
    await entra('mercado');
    await screen.getByLabelText('Título').fill('hex s');
    await toca('Buscar', { exact: true });
    await expect.poll(() => conDatos().length).toBe(3);
    await entra('mercado-producto');
    llegaAlFinal('Modelo / EAN', conDatos()[0]);
    llegaAlFinal('Publicación', conDatos()[1]);
    await toca(/categor/i, { rol: 'tab' });
    await screen.getByLabelText('Categoría', { exact: true }).fill('router');
    await toca('Buscar categoría');
    await expect.element(screen.getByRole('button', { name: 'Ver Routers', exact: true })).toBeInTheDocument();
    await entra('mercado-categorias');
    llegaAlFinal('Categoría', conDatos()[0]);
    await toca('Ver Routers', { exact: true });
    await expect.poll(() => conDatos()[0]?.querySelector('thead th')?.textContent).toBe('#');
    await entra('mercado-ranking');
    llegaAlFinal('Nombre', conDatos()[0]);
  });

  it('Sueldos: bank data and overtime', async () => {
    await abrir(<RRHHSueldos />);
    await tablas('sueldos', ['Nombre', 'Apellido y Nombre']);
    await abreFila('sueldos-fila', 3, ['0000003100010000000001', 'alias.inventado.uno']);
  });

  it('Gestión PM: by PM and by brand, with a brand open', async () => {
    await abrir(<GestionPM />);
    await expect.element(screen.getByText('TP-LINK').first()).toBeVisible();
    await entra('gestion-pm');
    await toca('Por Marca');
    screen.getByText('TP-LINK').first().element().click();
    await expect.element(screen.getByRole('button', { name: /^Asignar/ })).toBeVisible();
    await toca('Cambiar', { exact: true });
    await entra('gestion-pm-marca');
    expect(escrituras).toEqual([]);
  });

  it('Stats test page: one block under the other', async () => {
    await abrir(<TestStatsDinamicos />);
    await toca('Calcular Stats Dinámicos');
    await expect.poll(() => conDatos().length).toBeGreaterThan(0);
    await entra('test-stats');
  });
});
