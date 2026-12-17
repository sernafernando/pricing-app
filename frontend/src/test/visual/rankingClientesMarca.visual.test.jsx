/**
 * The customers ranking by brand (metricas-fuera-ranking-clientes owner L4, Daniela D1 "ranking por marcas") and
 * Clientes' "Ver ranking" -- the real pages, real CSS, real Chromium, at 1440 next to the expanded sidebar, light
 * theme, INVENTED data. The ranking's Marca button sits in its bar, its dropdown stays inside the page, the chosen
 * brands are named in the totals and the default columns still fit the card. With `VITE_RANKING_CLIENTES_SHOTS_DIR`
 * it also takes the review screenshots (a DEV aid, never a committed baseline):
 *
 *   VITE_RANKING_CLIENTES_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/rankingClientesMarca.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api, { productosAPI } from '../../services/api';
import MetricasML from '../../pages/MetricasML';
import Clientes from '../../pages/Clientes';
import Sidebar from '../../components/Sidebar';
import layout from '../../components/AppLayout.module.css';
import { FUERA_BOARD_RESPONSE } from './metricasMlCanalFixtures';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

const SHOTS_DIR = import.meta.env.VITE_RANKING_CLIENTES_SHOTS_DIR;
const ROOT_ID = 'capturas-root';

const MARCAS = ['MARCA IMPRESORAS', 'MARCA MONITORES', 'MARCA REDES', 'MARCA ACCESORIOS', 'MARCA AUDIO'];
const BOARD = {
  ...FUERA_BOARD_RESPONSE,
  facets: { ...FUERA_BOARD_RESPONSE.facets, product: { marcas: MARCAS, categorias: [], subcategorias: [], pms: [] } },
};

const NOMBRES = [
  'FERRETERIA EL TALLER SRL',
  'TECNO OFICINA SA',
  'LIBRERIA CENTRAL',
  'DISTRIBUIDORA NORTE SA',
  'ESCUELA TECNICA 12',
  'GOMEZ MARIA LAURA',
  'CONSTRUCTORA RIO SA',
];
const cliente = (nombre, i) => {
  const venta = 980000 - i * 120000;
  return {
    cliente: `c:${1000 + i}`,
    nombre,
    codigo: String(1000 + i),
    vendedores: [['Vendedora Uno', 'Vendedor Dos', 'Vendedora Tres'][i % 3]],
    unidades: 42 - i * 5,
    compras: 1 + (i % 4),
    devoluciones_unidades: i === 2 ? 1 : 0,
    devoluciones_importe: i === 2 ? 23000 : 0,
    devoluciones_importe_con_iva: i === 2 ? 27830 : 0,
    ventas_sin_iva: venta,
    ventas_con_iva: venta * 1.21,
    ticket_promedio: Math.round(venta / (1 + (i % 4))),
    variacion_pct: [35.2, null, -8.4, 12, null, 4.1, -22.7][i],
    primera_compra: '2026-08-03',
    ultima_compra: `2026-12-0${1 + i}`,
    dias_sin_comprar: 1 + i,
    frecuencia_dias: 12,
    atrasado: false,
    condicion_venta: '01-Contado',
    condiciones_venta: ['01-Contado'],
    top_marcas: ['MARCA IMPRESORAS'],
    top_rubros: ['IMPRESION'],
    telefonos: [],
    emails: [],
    vendedor_cliente: null,
  };
};
const CLIENTES = { rows: NOMBRES.map(cliente), datos_desde: '2026-08-03', consumidor_final_operaciones: 0 };
const LISTADO = NOMBRES.slice(0, 4).map((nombre, i) => ({
  cust_id: 1000 + i,
  cust_name: nombre,
  cust_taxnumber: `30-${70000000 + i}-1`,
  cust_city: 'Ciudad',
  state_desc: 'Buenos Aires',
  activo: true,
}));

const respuesta = (url) => {
  if (url === '/ml-metricas/board') return BOARD;
  if (url === '/ml-metricas/board/clientes') return CLIENTES;
  if (url === '/clientes/campos-disponibles') return { campos: [] };
  if (url.startsWith('/clientes?')) return { clientes: LISTADO, total: LISTADO.length, total_pages: 1 };
  if (url.startsWith('/clientes/filtros/') || url === '/usuarios/pms') return [];
  return {};
};

beforeEach(async () => {
  vi.restoreAllMocks();
  vi.spyOn(api, 'get').mockImplementation((url) => Promise.resolve({ data: respuesta(url) }));
  vi.spyOn(api, 'post').mockResolvedValue({ data: { chats: { 1000: 11, 1001: 12 } } });
  vi.spyOn(api, 'put').mockResolvedValue({ data: {} });
  for (const name of ['marcas', 'subcategorias', 'obtenerMarcasPorPMs', 'obtenerSubcategoriasPorPMs']) {
    if (typeof productosAPI?.[name] === 'function') vi.spyOn(productosAPI, name).mockResolvedValue({ data: {} });
  }
  await page.viewport(1440, 900);
  setTheme('light');
});

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

const renderAt = (path, children) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden="false">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            {children}
          </main>
        </div>
      </div>
    </MemoryRouter>,
  );

// The ranking at the top of the scrolled main area, its bar and first rows in view.
const alRanking = async () => {
  await new Promise((resolve) => setTimeout(resolve, 300)); // the board above settles first
  const vista = document.querySelector('[data-clientes]');
  vista.scrollIntoView({ block: 'start' });
  vista.closest('main').scrollBy(0, -72);
  await new Promise((resolve) => setTimeout(resolve, 100));
};

describe('Ranking de clientes por marca (visual, 1440 light)', () => {
  it('the Marca button in the ranking bar offers the brands; its dropdown stays inside the page', async () => {
    const screen = await renderAt('/metricas-ml?canal=fuera&resumen=clientes', <MetricasML />);
    const filtro = screen.getByRole('group', { name: 'Filtrar el ranking por marca' });
    await expect.element(filtro.getByRole('button', { name: /^Marca/ })).toBeVisible();
    await expect.element(screen.getByRole('table', { name: 'Clientes' })).toBeVisible();
    await alRanking();
    await filtro.getByRole('button', { name: /^Marca/ }).click();
    await filtro.getByRole('checkbox', { name: 'MARCA IMPRESORAS' }).click();
    await expect.element(screen.getByText('Solo compras de MARCA IMPRESORAS')).toBeVisible();
    await filtro.getByRole('checkbox', { name: 'MARCA MONITORES' }).click();
    await expect.element(screen.getByText('Solo compras de MARCA IMPRESORAS, MARCA MONITORES')).toBeVisible();
    const dropdown = filtro.element().querySelector('h3').closest('div').parentElement;
    expect(dropdown.getBoundingClientRect().right).toBeLessThanOrEqual(1440);
    await alRanking();
    await shot('01-ranking-clientes-filtro-marca-abierto-1440-light');
  });

  it('with brands chosen the totals name them and the default columns fit the card', async () => {
    const screen = await renderAt('/metricas-ml?canal=fuera&resumen=clientes&marcas=MARCA+IMPRESORAS', <MetricasML />);
    await expect.element(screen.getByText('Solo compras de MARCA IMPRESORAS')).toBeVisible();
    await expect.element(screen.getByRole('cell', { name: /FERRETERIA EL TALLER SRL/ })).toBeVisible();
    const filtro = screen.getByRole('group', { name: 'Filtrar el ranking por marca' });
    expect(filtro.getByRole('button', { name: /^Marca/ }).element().textContent).toBe('Marca1');
    const pedidos = api.get.mock.calls.filter(([url]) => url === '/ml-metricas/board/clientes');
    expect(pedidos.at(-1)[1].params.marcas).toBe('MARCA IMPRESORAS');
    const scroller = document.querySelector('[data-clientes] [data-table-shell-scroller]');
    expect(scroller.scrollWidth).toBeLessThanOrEqual(scroller.clientWidth + 1);
    await alRanking();
    await shot('02-ranking-clientes-por-marca-1440-light');
  });

  it('Clientes: "Ver ranking" in the header, next to Exportar', async () => {
    const screen = await renderAt('/clientes', <Clientes />);
    const link = screen.getByRole('link', { name: 'Ver ranking' });
    await expect.element(link).toBeVisible();
    expect(link.element().getAttribute('href')).toBe('/metricas-ml?canal=fuera&resumen=clientes');
    const exportar = screen.getByRole('button', { name: 'Exportar' }).element().getBoundingClientRect();
    const ver = link.element().getBoundingClientRect();
    expect(Math.abs(ver.top - exportar.top)).toBeLessThanOrEqual(2);
    expect(ver.right).toBeLessThanOrEqual(exportar.left);
    await shot('03-clientes-ver-ranking-1440-light');
  });
});

// "<column>: header <l>-<r> vs cell <l>-<r>" for every column whose header box is off its cells' box by over 1 px.
// Headers follow the app-wide rule (shared table styles); here only the boxes must coincide.
const desalineadas = () => {
  const out = [];
  for (const th of document.querySelectorAll('[data-clientes] thead th[data-column]')) {
    const h = th.getBoundingClientRect();
    for (const td of document.querySelectorAll(`[data-clientes] tbody td[data-column="${th.dataset.column}"]`)) {
      const c = td.getBoundingClientRect();
      if (Math.abs(h.left - c.left) > 1 || Math.abs(h.right - c.right) > 1) {
        out.push(`${th.dataset.column}: header ${Math.round(h.left)}-${Math.round(h.right)} vs cell ${Math.round(c.left)}-${Math.round(c.right)}`);
        break;
      }
    }
  }
  // The customers' names start on one line whatever their position's digits (1, 10, 103).
  const nombres = new Set([...document.querySelectorAll('[data-clientes] tbody td[data-column="nombre"]')]
      .map((td) => Math.round(td.querySelector('[title]').getBoundingClientRect().left)));
  if (nombres.size > 1) out.push(`names start at ${[...nombres].join(', ')}`);
  return out;
};

describe('Ranking de clientes layout (visual, 1440 light and dark)', () => {
  it.each(['light', 'dark'])('the ranking in %s theme', async (theme) => {
    setTheme(theme);
    // 104 customers, some with long names, so 1-, 2- and 3-digit positions share the screen once sorted by name.
    const largos = Array.from({ length: 97 }, (_, i) => ({
      ...cliente(i % 3 ? `CLIENTE DE PRUEBA ${i + 8}` : `COOPERATIVA DE TRABAJO Y CONSUMO REGIONAL LIMITADA ${i + 8}`, 6),
      cliente: `c:${2000 + i}`,
      codigo: String(2000 + i),
      ventas_sin_iva: 100000 - i * 900,
    }));
    const muchos = { ...CLIENTES, rows: [...CLIENTES.rows, ...largos] };
    api.get.mockImplementation((url) => Promise.resolve({ data: url === '/ml-metricas/board/clientes' ? muchos : respuesta(url) }));
    const screen = await renderAt('/metricas-ml?canal=fuera&resumen=clientes', <MetricasML />);
    await expect.element(screen.getByRole('cell', { name: /FERRETERIA EL TALLER SRL/ })).toBeVisible();
    await screen.getByRole('table', { name: 'Clientes' }).getByRole('button', { name: 'Cliente' }).click();
    // Layout only (owner 16/12 "se ve mal / desordenado"): no header cut, the default columns fit the card, the
    // Marca and Columnas buttons equally tall and the totals off the card's edge.
    for (const th of document.querySelectorAll('[data-clientes] thead th')) {
      const label = th.querySelector('span') ?? th;
      expect(label.scrollWidth, th.textContent).toBeLessThanOrEqual(label.clientWidth + 1);
    }
    const scroller = document.querySelector('[data-clientes] [data-table-shell-scroller]');
    expect(scroller.scrollWidth).toBeLessThanOrEqual(scroller.clientWidth + 1);
    const vistaEl = document.querySelector('[data-clientes]');
    const marca = vistaEl.querySelector('[data-filter="marcas"]').getBoundingClientRect();
    const columnas = [...vistaEl.querySelectorAll('button')].find((b) => b.textContent.includes('Columnas')).getBoundingClientRect();
    const mios = screen.getByText('Mis clientes').element().getBoundingClientRect();
    expect([marca.height, mios.height, columnas.height]).toEqual([columnas.height, columnas.height, columnas.height]);
    expect(Math.abs(marca.bottom - columnas.bottom)).toBeLessThanOrEqual(1);
    const vista = document.querySelector('[data-clientes]').getBoundingClientRect();
    const totales = screen.getByRole('region', { name: 'Totales de clientes' }).element().getBoundingClientRect();
    expect(totales.left - vista.left).toBeGreaterThanOrEqual(8);
    // Owner 16/12 "las columnas no coinciden bien con la línea de arriba": each header spans exactly its cells.
    expect(desalineadas()).toEqual([]);
    await alRanking();
    document.querySelector('[data-clientes]').closest('main').scrollBy(0, -48); // the card's top edge in view
    await shot(`ranking-clientes-1440-${theme}`);
    // More columns from the picker: the table scrolls sideways and headers still span their cells.
    const vistaBotones = [...document.querySelectorAll('[data-clientes] button')];
    vistaBotones.find((b) => b.textContent.includes('Columnas')).click();
    for (const name of ['CUIT', 'Condición IVA', 'Localidad', 'Primera compra']) {
      await screen.getByRole('checkbox', { name, exact: true }).click();
    }
    const ancho = document.querySelector('[data-clientes] [data-table-shell-scroller]');
    expect(ancho.scrollWidth).toBeGreaterThan(ancho.clientWidth);
    ancho.scrollLeft = ancho.scrollWidth;
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(desalineadas()).toEqual([]);
    vistaBotones.find((b) => b.textContent.includes('Columnas')).click(); // the picker closed for the screenshot
    await new Promise((resolve) => setTimeout(resolve, 100));
    await shot(`ranking-clientes-columnas-scroll-1440-${theme}`);
  });
});
