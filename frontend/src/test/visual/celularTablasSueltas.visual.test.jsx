/**
 * The pages that fit a phone except for their table (tablas-celular, phones 11): the five HR reports, PDF loads, the
 * pipeline's metrics, free shipping alerts, Claims, Ranking, overtime, the AI's actions, the banlist and the excluded
 * sellers. Every table slides under the column that names the row and reaches its last one. Real pages and CSS, real
 * Chromium; the data is invented (`celularTablasSueltasDatos.json`).
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularTablasSueltas.visual.test.jsx
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { llegaAlFinal, nadaCortado, quieto, sinAnchoDeMas } from './celularHelpers';
import DATOS from './celularTablasSueltasDatos.json';
import api from '../../services/api';
import { useAuthStore } from '../../store/authStore';
import AccionesIa from '../../pages/AccionesIa';
import Banlist from '../../pages/Banlist';
import CargasPdf from '../../pages/CargasPdf';
import ClaimsDashboard from '../../pages/ClaimsDashboard';
import ConsultasRanking from '../../pages/ConsultasRanking';
import CrmPipelineMetricas from '../../pages/CrmPipelineMetricas';
import FreeShippingAlerts from '../../pages/FreeShippingAlerts';
import RRHHHorasExtras from '../../pages/RRHHHorasExtras';
import RRHHReportes from '../../pages/RRHHReportes';
import VendedoresExcluidos from '../../pages/VendedoresExcluidos';

const tienePermiso = () => true;
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ permisos: [], tienePermiso, tieneAlgunPermiso: tienePermiso, cargandoPermisos: false }) }));
vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ subscribe: () => () => {}, subscribeOpen: () => () => {}, isDegraded: () => false, connected: false }) }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;

/** Whatever the page writes: opening, sliding and tapping a row must leave it empty. */
let escrituras;
beforeEach(() => {
  escrituras = [];
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  useAuthStore.setState({ user: { id: 1, rol: 'SUPERADMIN' } });
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    if (config.method !== 'get') escrituras.push(`${config.method} ${ruta}`);
    const data = DATOS[config.params?.estado === 'por_aprobar' ? 'por_aprobar' : ruta] ?? [];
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
  /** At its end, the pinned cell covers less than half of the last one, and no text runs over the next cell. */
  const seLee = (columna, tabla) => {
    const i = [...tabla.querySelectorAll('thead th')].findIndex((th) => th.textContent.trim() === columna);
    const fila = tabla.querySelector('tbody tr');
    const ultima = fila.lastElementChild.getBoundingClientRect();
    expect(fila.children[i].getBoundingClientRect().right - ultima.left).toBeLessThan(ultima.width / 2);
    const encima = [...fila.children].filter((td) => getComputedStyle(td).overflowX === 'visible' && td.scrollWidth > td.clientWidth + 1);
    expect(encima.map((td) => td.outerHTML)).toEqual([]);
  };
  /** Each table reaches its last column with the name of the row in sight. `columnas`: the header of each one. */
  const tablas = async (nombre, columnas) => {
    await expect.poll(() => conDatos().length, { timeout: 4000 }).toBe(columnas.length);
    await entra(nombre);
    columnas.forEach((columna, i) => {
      llegaAlFinal(columna, conDatos()[i]);
      seLee(columna, conDatos()[i]);
    });
    await foto(`${nombre}-final`);
  };
  /** A tap on the row's name opens it whole. */
  const abreFila = async (nombre, columna, textos, tabla = conDatos()[0]) => {
    tabla.parentElement.scrollLeft = 0;
    tabla.querySelector(`tbody tr > :nth-child(${columna})`).click();
    await expect.poll(() => document.querySelector('[role="dialog"] dl')).not.toBeNull();
    await quieto();
    await foto(nombre);
    for (const texto of textos) expect(document.querySelector('[role="dialog"]:has(dl)').textContent).toContain(texto);
    expect(escrituras).toEqual([]);
    await toca('Cerrar', { exact: true });
  };

  it('RRHH, Reportes: the five of them', async () => {
    await abrir(<RRHHReportes />);
    for (const [pestana, nombre, tablasDe] of [
      [/^Presentismo/, 'presentismo', 1],
      [/^Sanciones/, 'sanciones', 3],
      [/^Vacaciones/, 'vacaciones', 1],
      [/^Cuenta/, 'cuenta-corriente', 1],
      [/^Horas/, 'horas', 1],
    ]) {
      await toca(pestana);
      await toca('Generar');
      const columnas = nombre === 'sanciones' ? ['Empleado', 'Tipo', 'Empleado'] : ['Empleado'];
      expect(columnas).toHaveLength(tablasDe);
      await tablas(`reporte-${nombre}`, columnas);
      await abreFila(`reporte-${nombre}-fila`, 1, ['Laura Gómez']);
    }
    // The detail of an employee, from the row's sheet: its button says what it opens.
    await userEvent.click(conDatos()[0].querySelector('tbody td'));
    await expect.element(screen.getByRole('dialog').getByRole('button', { name: 'Ver detalle de Laura Gómez' })).toBeVisible();
    await foto('reporte-horas-hoja');
    await toca('Cerrar', { exact: true });
    conDatos()[0].querySelector('tbody button').click();
    await expect.poll(() => conDatos().length).toBe(2);
    await entra('reporte-horas-detalle');
  });

  it('PDF loads: a tap on a row still chooses it', async () => {
    await abrir(<CargasPdf />);
    await tablas('cargas', ['Fecha de carga']);
    const fila = conDatos()[0].querySelectorAll('tbody tr')[1];
    fila.children[0].click();
    await expect.poll(() => fila.getAttribute('aria-selected')).toBe('true');
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    await entra('cargas-elegida');
  });

  it('Pipeline metrics', async () => {
    await abrir(<CrmPipelineMetricas />);
    await tablas('pipeline', ['Vendedor', 'Vendedor']);
    await abreFila('pipeline-fila', 2, ['Ponderado abierto']);
  });

  it('Free shipping alerts', async () => {
    await abrir(<FreeShippingAlerts />);
    await tablas('envio-gratis', ['Titulo']);
    await abreFila('envio-gratis-fila', 2, ['Router Inalámbrico Archer AX55', 'MLA1100000010']);
  });

  it('Claims and returns: a tap on a row still opens the claim', async () => {
    await abrir(<ClaimsDashboard />);
    await tablas('claims', ['Claim']);
    await toca('Sincronizar ML');
    await expect.element(screen.getByText(/^Sincronización terminada/)).toBeVisible();
    await entra('claims-sincronizado');
    expect(escrituras.splice(0)).toEqual(['post /claims-dashboard/sync']);
    await toca(/^Devoluciones/);
    await tablas('claims-devoluciones', ['Claim']);
    conDatos()[0].querySelector('tbody td').click();
    await expect.element(screen.getByText('RMA-1000')).toBeVisible();
    await foto('claims-detalle');
    expect(document.querySelector('[role="dialog"] dl')).toBeNull();
  });

  it('Ranking and its summary', async () => {
    await abrir(<ConsultasRanking />);
    await tablas('ranking', ['Descripción']);
    await abreFila('ranking-fila', 2, ['Router Inalámbrico Archer AX55', '7790000001210']);
    // The list of warehouses, with its buttons, inside the screen.
    await toca(/^Depósitos/);
    const lista = screen.getByRole('dialog', { name: 'Seleccionar depósitos' });
    await expect.element(lista).toBeVisible();
    await entra('ranking-depositos');
    const caja = lista.element().getBoundingClientRect();
    expect([caja.left >= 0, caja.right <= ancho, caja.top >= 0, caja.bottom <= alto]).toEqual([true, true, true, true]);
    await toca('Cancelar');
    await toca('Resumen', { rol: 'tab' });
    await tablas('ranking-resumen', ['Marca']);
  });

  it('Overtime and its alerts', async () => {
    await abrir(<RRHHHorasExtras />);
    await expect.poll(() => document.querySelectorAll('details').length).toBeGreaterThan(0);
    const abreTodo = () => document.querySelectorAll('details').forEach((d) => { d.open = true; });
    abreTodo();
    await expect.poll(() => conDatos().length).toBeGreaterThan(0);
    await entra('horas-extras');
    conDatos().forEach((tabla) => llegaAlFinal('Fecha', tabla));
    await foto('horas-extras-final');
    await toca(/^Alertas/);
    await expect.poll(() => document.querySelector('details th')?.textContent).toBe('Severidad');
    abreTodo();
    await entra('horas-extras-alertas');
    conDatos().forEach((tabla) => llegaAlFinal('Tipo', tabla));
  });

  it("The AI's actions", async () => {
    await abrir(<AccionesIa />);
    await tablas('acciones-ia', ['Producto', 'Usuario / cliente']);
    // The switch keeps its shape: the 40 px minimum of a button would make it a circle.
    const interruptor = document.querySelector('button[role="switch"]');
    expect(interruptor.offsetWidth / interruptor.offsetHeight).toBeGreaterThan(1.5);
    await abreFila('acciones-ia-plan', 1, ['Router Inalámbrico Archer AX55', 'Web Transf.']);
    await abreFila('acciones-ia-fila', 2, ['Texto inventado'], conDatos()[1]);
  });

  it('Banlist: publications and products', async () => {
    await abrir(<Banlist />);
    await tablas('banlist', ['MLA']);
    await toca(/Producto/);
    await tablas('banlist-productos', ['Descripción']);
    await abreFila('banlist-productos-fila', 3, ['Router Inalámbrico Archer AX55', 'Eliminar']);
  });

  it('Excluded sellers', async () => {
    await abrir(<VendedoresExcluidos />);
    await tablas('excluidos', ['Nombre']);
  });
});
