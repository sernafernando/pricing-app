/**
 * RMA, Clientes and Tienda → Setup Markups on a phone (tablas-celular): the page never gets wider than the screen, every
 * table slides to its last column with the name of the row pinned, a tap opens one window only, and a window's title, X
 * and buttons can be reached. Real pages, real CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularRmaClientesTienda.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import Rma from '../../pages/Rma';
import Tienda from '../../pages/Tienda';
import Clientes from '../../pages/Clientes';
import SetupMarkups from '../../components/SetupMarkups';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  documentTemplatesAPI: { listar: () => Promise.resolve({ data: [] }) },
}));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const CASO = {
  id: 1, numero_caso: 'RMA-0001', fecha_caso: '2026-12-22', cliente_nombre: 'Distribuidora Inventada Del Sur SRL', cliente_numero: 44, ml_id: '2000001234567890', total_items: 2,
  estado: 'abierto', observaciones: 'Llegó con la caja abierta y sin el cargador', items: [],
};
const CLIENTE = {
  comp_id: 1, cust_id: 1000, cust_name: 'Distribuidora Inventada Del Sur SRL', cust_taxnumber: '30-00000000-0', cust_email: 'persona@example.com', cust_phone1: '11 5555-0000',
  vendedor_cliente: { asignable: true, sm_id: 9, nombre: 'Vendedor Inventado De Nombre Larguísimo Zona Sur Mayoristas' }, cust_city: 'Ciudad Inventada', state_desc: 'Buenos Aires', fc_desc: 'Responsable Inscripto', sm_name: 'Vendedor Inventado', cust_inactive: false,
};
const PRODUCTO = { item_id: 5, codigo: '7790000000010', descripcion: 'Router inventado de doble banda con antenas externas y soporte de pared', markup_id: 11, markup_sugerido: 18, marca: 'Marca Inventada', markup_porcentaje: 12.5, activo: true };
const MARCA = { comp_id: 1, brand_id: 3, brand_desc: 'Marca Inventada De Nombre Largo', markup_id: 4, markup_activo: true, markup_porcentaje: 21.4, markup_sugerido: 18, activo: true };
const ITEM = { id: 7, caso_id: 1, numero_caso: 'RMA-0001', serial_number: '7790000001210', producto_desc: 'Router inventado de doble banda', listo_envio_cliente: true, listo_envio_proveedor: true };
const ENVIO = {
  cust_id: 1000, cliente: { nombre: 'Distribuidora Inventada' }, supp_id: 5, proveedor: { nombre: 'Proveedor Inventado' }, proveedor_nombre: 'Proveedor Inventado',
  cantidad_items: 1, items: [ITEM], items_enviados: [],
};
const varios = (fila, clave) => Array.from({ length: 8 }, (_, i) => ({ ...fila, [clave]: fila[clave] + i }));

const RESPUESTAS = [
  [/^\/rma-seguimiento$/, { items: varios(CASO, 'id'), total: 8, total_pages: 1 }],
  [/^\/rma-seguimiento\/stats\/resumen$/, { total: 8, abiertos: 8, por_estado: [] }],
  [/^\/rma-seguimiento\/envios-(cliente|proveedor)\/pendientes$/, [ENVIO]],
  [/^\/rma-seguimiento\/para-borrar$/, { items: [], counts: { pendientes: 0, revisados: 0, todos: 0 } }],
  [/^\/rma-seguimiento\/stats\/detallado$/, { totales: { items: 9, casos: 8, abiertos: 5, cerrados: 3 }, dimensiones: {} }],
  [/^\/rma-seguimiento\/\d+$/, CASO],
  [/^\/clientes\/\d+\?/, CLIENTE],
  [/^\/mail\/mensajes$/, { mensajes: [] }],
  [/^\/clientes\?/, { clientes: varios(CLIENTE, 'cust_id'), total: 8, total_pages: 1 }],
  [/^\/clientes\/campos-disponibles$/, { campos: [{ key: 'cust_name', label: 'Nombre' }] }],
  [/^\/markups-tienda\/config\//, { valor: 8 }],
  [/^\/markups-tienda\/brands/, varios(MARCA, 'brand_id')],
  [/^\/markups-tienda\/stats$/, { total_marcas: 42, total_con_markup: 30, total_sin_markup: 12, markup_promedio: 21.4 }],
  [/^\/markups-tienda\/productos$/, varios(PRODUCTO, 'item_id')],
];

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  api.get.mockImplementation((url) => Promise.resolve({ data: RESPUESTAS.find(([ruta]) => ruta.test(url))?.[1] ?? [] }));
});

async function pantalla(ancho, alto, theme, ui) {
  await page.viewport(ancho, alto);
  setTheme(theme);
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const quieto = () => Promise.all(document.getAnimations().filter((a) => a.effect.getComputedTiming().endTime !== Infinity).map((a) => a.finished.catch(() => {})));
const sinAnchoDeMas = () => expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
/** On screen, whole, and with nothing over it. */
const seToca = (el) => {
  const r = el.getBoundingClientRect();
  expect(r.left).toBeGreaterThanOrEqual(0);
  expect(r.right).toBeLessThanOrEqual(window.innerWidth);
  expect(r.top).toBeGreaterThanOrEqual(0);
  expect(r.bottom).toBeLessThanOrEqual(window.innerHeight);
  expect(el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2))).toBe(true);
};
const ventanas = () => {
  const capas = [...document.body.querySelectorAll('*')].filter((e) => {
    const r = e.getBoundingClientRect();
    return getComputedStyle(e).position === 'fixed' && r.width >= window.innerWidth && r.height >= window.innerHeight;
  });
  return capas.filter((e) => !capas.some((otra) => otra !== e && otra.contains(e)));
};
/** Slides the table to its end: its last column is whole and the one that names the row is still there. */
function llegaAlFinal(tabla, nombre) {
  const caja = tabla.parentElement;
  caja.scrollIntoView({ block: 'center' });
  caja.scrollLeft = caja.scrollWidth;
  const borde = caja.getBoundingClientRect();
  const titulos = [...tabla.querySelectorAll('thead th')];
  expect(titulos.at(-1).getBoundingClientRect().right).toBeLessThanOrEqual(borde.right + 1);
  const fija = titulos.find((th) => th.textContent.trim() === nombre).getBoundingClientRect();
  expect(fija.left).toBeGreaterThanOrEqual(borde.left - 1);
  expect(fija.right).toBeLessThan(borde.right);
  // The pinned cell covers its whole row: nothing that slides shows above or below it.
  const fila = tabla.querySelector('tbody tr');
  const celda = fila.children[titulos.findIndex((th) => th.textContent.trim() === nombre)].getBoundingClientRect();
  expect(Math.abs(celda.height - fila.getBoundingClientRect().height)).toBeLessThanOrEqual(2);
}
const tablas = () => [...document.querySelectorAll('table')];

describe.each([
  [360, 640, 'light'],
  [390, 844, 'light'],
  [390, 844, 'dark'],
])('on a phone, %ix%i (%s)', (ancho, alto, theme) => {
  it('RMA: every tab fits, and the table reaches its last column with the case pinned', async () => {
    const screen = await pantalla(ancho, alto, theme, <Rma />);
    await expect.element(screen.getByText('RMA-0001').first()).toBeVisible();
    sinAnchoDeMas();
    await shot(`rma-${ancho}-${theme}`);
    llegaAlFinal(tablas()[0], 'Caso');
    for (const nombre of ['Envios a Proveedor', 'Envios a Cliente', 'Para borrar', 'Métricas']) {
      const solapa = screen.getByRole('button', { name: nombre }).element();
      solapa.scrollIntoView({ inline: 'center', block: 'center' });
      seToca(solapa);
      solapa.click();
      await new Promise((r) => setTimeout(r, 150));
      sinAnchoDeMas();
    }
    await shot(`rma-metricas-${ancho}-${theme}`);
  });

  it('RMA: the shipments keep the case pinned, not its checkbox', async () => {
    const screen = await pantalla(ancho, alto, theme, <Rma />);
    for (const [solapa, nombre] of [['Envios a Cliente', 'Distribuidora Inventada'], ['Envios a Proveedor', 'Proveedor Inventado']]) {
      screen.getByRole('button', { name: solapa }).element().click();
      const grupo = screen.getByText(nombre, { exact: true }).first();
      await expect.element(grupo).toBeVisible();
      if (!tablas().length) grupo.element().click();
      await expect.poll(() => tablas().length).toBe(1);
      llegaAlFinal(tablas()[0], 'Caso');
    }
  });

  it('RMA: a tap on a case opens its window alone, with its X and its buttons in reach', async () => {
    const screen = await pantalla(ancho, alto, theme, <Rma />);
    await expect.element(screen.getByText('RMA-0001').first()).toBeVisible();
    document.querySelector('tbody td').click();
    const guardar = screen.getByRole('button', { name: 'Guardar' });
    await expect.element(guardar).toBeVisible();
    await quieto();
    expect(ventanas()).toHaveLength(1);
    seToca(document.querySelector('[aria-label="Cerrar modal"]'));
    seToca(guardar.element());
    seToca(screen.getByRole('button', { name: 'Cancelar' }).element());
    seToca(screen.getByRole('button', { name: 'Eliminar caso' }).element());
    const botones = ['Eliminar caso', 'Cancelar', 'Guardar'].map((name) => screen.getByRole('button', { name }).element().getBoundingClientRect().top);
    expect(Math.max(...botones) - Math.min(...botones)).toBeLessThan(2);
    const solapas = [...ventanas()[0].querySelectorAll('.modal-tab')];
    expect(solapas.length).toBeGreaterThan(3);
    seToca(solapas[0]);
    solapas.forEach((solapa, i) => {
      expect(solapa.scrollWidth).toBeLessThanOrEqual(solapa.clientWidth + 1);
      if (i) expect(solapa.getBoundingClientRect().left).toBeGreaterThanOrEqual(solapas[i - 1].getBoundingClientRect().right - 1);
    });
    solapas.at(-1).scrollIntoView({ inline: 'end' });
    seToca(solapas.at(-1));
    for (const campo of ventanas()[0].querySelectorAll('input:not([type="checkbox"]), select, textarea')) {
      const caja = campo.parentElement.getBoundingClientRect();
      expect(campo.getBoundingClientRect().right).toBeLessThanOrEqual(caja.right + 1);
    }
    await shot(`rma-caso-${ancho}-${theme}`);
  });

  it('Clientes: fits, the table slides with the name pinned, and a tap opens one window', async () => {
    const screen = await pantalla(ancho, alto, theme, <Clientes />);
    await expect.element(screen.getByText(CLIENTE.cust_name).first()).toBeVisible();
    sinAnchoDeMas();
    await shot(`clientes-${ancho}-${theme}`);
    llegaAlFinal(tablas()[0], 'Nombre');
    document.querySelector('tbody td').click();
    expect(ventanas()).toHaveLength(0);
    screen.getByText(CLIENTE.cust_name).first().element().click();
    await expect.poll(() => ventanas().length).toBe(1);
    await quieto();
    sinAnchoDeMas();
    seToca(document.querySelector('[aria-label="Cerrar modal"]'));
    const vendedor = document.querySelector('select[aria-label="Vendedor del cliente"]');
    expect(vendedor.getBoundingClientRect().right).toBeLessThanOrEqual(vendedor.closest('[class*="section"]').getBoundingClientRect().right + 1);
    // What the browser's bar leaves: the card never fills more than that (its title and Cerrar would be cut).
    const ficha = document.querySelector('[aria-label="Cerrar modal"]').closest('[class*="modal"]');
    expect(getComputedStyle(ficha).maxHeight).toBe(`${window.innerHeight - 16}px`);
    vendedor.scrollIntoView({ block: 'center' });
    await shot(`clientes-detalle-${ancho}-${theme}`);
  });

  it('Setup Markups: fits, and both tables reach their buttons with the brand or the product pinned', async () => {
    const screen = await pantalla(ancho, alto, theme, <div style={{ padding: 32 }}><SetupMarkups /></div>);
    await expect.poll(() => tablas().length).toBe(2);
    await expect.element(screen.getByText('Marca Inventada De Nombre Largo').first()).toBeInTheDocument();
    sinAnchoDeMas();
    const cifras = screen.getByText('Markup Promedio').element().closest('[class*="statCard"]');
    expect(cifras.getBoundingClientRect().right).toBeLessThanOrEqual(cifras.parentElement.getBoundingClientRect().right + 1);
    await shot(`markups-${ancho}-${theme}`);
    llegaAlFinal(tablas()[0], 'Marca');
    await shot(`markups-tabla-${ancho}-${theme}`);
    llegaAlFinal(tablas()[1], tablas()[1].querySelectorAll('thead th')[1].textContent.trim());
    expect(api.post).not.toHaveBeenCalled();
  });

  it.each([
    [0, 'Markup Gremio', '/markups-tienda/brands/1/3/markup', 'markup_porcentaje'],
    [0, 'Sugerido', '/markups-tienda/brands/1/3/markup', 'markup_sugerido'],
    [1, 'Markup Gremio', '/markups-tienda/productos/5/markup', 'markup_porcentaje'],
    [1, 'Sugerido', '/markups-tienda/productos/5/markup', 'markup_sugerido'],
  ])('Setup Markups, table %i, %s: the number being typed, its Save and its Cancel are on screen together', async (cual, columna, url, campo) => {
    api.post.mockResolvedValue({ data: {} });
    const screen = await pantalla(ancho, alto, theme, <div style={{ padding: 32 }}><SetupMarkups /></div>);
    await expect.poll(() => tablas().length).toBe(2);
    const tabla = tablas()[cual];
    const titulos = [...tabla.querySelectorAll('thead th')].map((th) => th.textContent.trim());
    const fila = tabla.querySelector('tbody tr');
    const nombre = fila.children[1].querySelector('strong')?.textContent ?? fila.children[1].textContent;
    const valor = fila.children[titulos.findIndex((t) => t.startsWith(columna))].querySelector('[class*="markupDisplay"]');
    // The keyboard takes the lower half of a phone: everything must fit in what is left.
    const abrir = async () => {
      valor.click();
      await expect.poll(() => document.activeElement?.tagName).toBe('INPUT');
      await page.viewport(ancho, Math.round(alto * 0.55));
    };
    await abrir();
    const dialogo = screen.getByRole('dialog', { name: nombre });
    await expect.element(dialogo).toBeVisible();
    expect(tabla.querySelectorAll('input:not([type="checkbox"])')).toHaveLength(0);
    const numero = document.activeElement;
    const guardar = dialogo.getByRole('button', { name: 'Guardar' });
    const cancelar = dialogo.getByRole('button', { name: 'Cancelar' });
    [numero, guardar.element(), cancelar.element()].forEach(seToca);
    expect(numero.scrollWidth).toBeLessThanOrEqual(numero.clientWidth);
    await shot(`markups-editar-${cual}-${campo}-${ancho}-${theme}`);

    // Cancel saves nothing.
    cancelar.element().click();
    await expect.poll(() => document.querySelector('[role="dialog"]')).toBeNull();
    expect(api.post).not.toHaveBeenCalled();

    // A comma is a decimal, and letters never get in.
    await abrir();
    expect(dialogo.getByRole('textbox').element().getBoundingClientRect().height).toBe(44);
    expect(getComputedStyle(dialogo.getByRole('textbox').element()).fontSize).toBe('16px');
    await dialogo.getByRole('textbox').fill('12,75');
    await dialogo.getByRole('textbox').fill('12,75x');
    await expect.element(dialogo.getByRole('textbox')).not.toHaveValue('12,75x');
    await dialogo.getByRole('textbox').fill('12,75');
    await dialogo.getByRole('button', { name: 'Guardar' }).click();
    await expect.poll(() => api.post.mock.calls.length).toBe(1);
    expect(api.post.mock.calls[0][0]).toBe(url);
    expect(api.post.mock.calls[0][1][campo]).toBe(12.75);
    await expect.poll(() => document.querySelector('[role="dialog"]')).toBeNull();
  });

  it('Setup Markups: the message of a wrong number never covers the sheet', async () => {
    const screen = await pantalla(ancho, alto, theme, <div style={{ padding: 32 }}><SetupMarkups /></div>);
    await expect.poll(() => tablas().length).toBe(2);
    tablas()[0].querySelector('[class*="markupDisplay"]').click();
    const dialogo = screen.getByRole('dialog');
    await dialogo.getByRole('textbox').fill('');
    await page.viewport(ancho, Math.round(alto * 0.55));
    dialogo.getByRole('button', { name: 'Guardar' }).element().click();
    const aviso = screen.getByText('Ingresá un markup válido');
    await expect.element(aviso).toBeVisible();
    await quieto();
    seToca(screen.getByRole('button', { name: 'Cerrar notificación' }).element());
    [dialogo.getByRole('textbox'), dialogo.getByRole('button', { name: 'Guardar' }), dialogo.getByRole('button', { name: 'Cancelar' })].forEach((e) => seToca(e.element()));
    await shot(`markups-aviso-${ancho}-${theme}`);
    expect(api.post).not.toHaveBeenCalled();
  });

  it('Setup Markups: the pencil and the bin of a row can be tapped in both tables', async () => {
    await pantalla(ancho, alto, theme, <div style={{ padding: 32 }}><SetupMarkups /></div>);
    await expect.poll(() => tablas().length).toBe(2);
    for (const tabla of tablas()) {
      const caja = tabla.parentElement;
      caja.scrollIntoView({ block: 'center' });
      caja.scrollLeft = caja.scrollWidth;
      const fija = tabla.querySelector('tbody tr').children[1].getBoundingClientRect();
      const botones = [...tabla.querySelectorAll('tbody tr:first-child td:last-child button')];
      expect(botones).toHaveLength(2);
      const nombre = tabla.querySelector('tbody tr').children[1];
      [nombre, ...nombre.querySelectorAll('strong')].forEach((e) => expect(e.scrollWidth).toBeLessThanOrEqual(e.clientWidth || e.scrollWidth));
      expect(Math.max(...[...nombre.querySelectorAll('strong')].map((e) => e.getBoundingClientRect().right), 0)).toBeLessThanOrEqual(fija.right);
      botones.forEach((boton) => {
        expect(boton.getBoundingClientRect().left).toBeGreaterThanOrEqual(fija.right);
        seToca(boton);
      });
    }
    await shot(`markups-botones-${ancho}-${theme}`);
  });

  it('Tienda, the previous table: the advanced filters never widen the page', async () => {
    window.localStorage.setItem('tienda.vistaNueva', '0');
    const screen = await pantalla(ancho, alto, theme, <Tienda />);
    const avanzados = screen.getByRole('button', { name: /Avanzados/ }).first();
    await expect.element(avanzados).toBeVisible();
    sinAnchoDeMas();
    avanzados.element().click();
    await expect.poll(() => document.querySelector('.advanced-filters-grid')).toBeTruthy();
    sinAnchoDeMas();
    await shot(`tienda-avanzados-${ancho}-${theme}`);
  });
});
