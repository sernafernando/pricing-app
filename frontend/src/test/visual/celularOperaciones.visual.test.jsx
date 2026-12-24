/**
 * Prearmado, Items sin MLA, Control Depósito and Gestión Full on a phone (tablas-celular): each page fits the screen,
 * its tables slide under a pinned name, a row opens whole, and the long filter lists wait in a sheet. Real pages and
 * CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularOperaciones.visual.test.jsx
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { llegaAlFinal, nadaCortado, quieto, seToca, sinAnchoDeMas } from './celularHelpers';
import api from '../../services/api';
import ControlDeposito from '../../pages/ControlDeposito';
import GestionFull from '../../pages/GestionFull';
import ItemsSinMLA from '../../pages/ItemsSinMLA';
import Prearmado from '../../pages/Prearmado';

const tienePermiso = () => true;
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ permisos: [], tienePermiso, tieneAlgunPermiso: tienePermiso, cargandoPermisos: false }) }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const DESCRIPCION = 'Router inventado de doble banda con antenas externas y puertos Gigabit';
const EAN = '7790000000010';
const FECHA = '2026-12-09T13:42:00';
const LISTAS = ['Clásica', '3 cuotas', '6 cuotas', '9 cuotas', '12 cuotas'];

const SERIALES = [1, 2].map((id) => ({ id, componente_item_id: 40 + id, componente_item_code: `COMP-INVENTADO-${id}`, componente_item_desc: DESCRIPCION, serial: id === 1 ? 'SN-INVENTADO-0001' : null, validado: id === 1, requiere_serie: id === 1 }));
const prearmado = (id, estado, extra) => ({ id, codigo: `PRE-2026-${id}`, combo_item_id: 500 + id, combo_item_code: `COMBO-INVENTADO-${id}`, combo_item_desc: `Combo inventado: ${DESCRIPCION}`, estado, seriales_validados: 1, seriales_total: 2, seriales_completos: false, incluye_windows: 'pro', consumido_por_soh_id: null, created_at: FECHA, notas: 'Nota inventada', seriales: SERIALES, ...extra });
const PREARMADOS = [prearmado(1, 'pendiente'), prearmado(2, 'en_proceso'), prearmado(3, 'armado'), prearmado(4, 'consumido', { consumido_por_soh_id: 123456 })];
const COMPONENTES = [{ item_id: 41, item_code: 'COMP-INVENTADO-1', item_desc: DESCRIPCION, cantidad_esperada: 2, requiere_serie: true, origen: 'bom' }, { item_id: 42, item_code: 'COMP-INVENTADO-2', item_desc: DESCRIPCION, cantidad_esperada: 1, requiere_serie: false, origen: 'bom' }];

const ITEM = { item_id: 123456, codigo: EAN, descripcion: DESCRIPCION, marca: 'Marca inventada', stock: 12, listas_sin_mla: LISTAS, listas_con_mla: ['Clásica'] };
const BANEADO = { id: 9, ...ITEM, motivo: 'Motivo inventado bastante largo para que no entre en la celda', usuario_nombre: 'Persona Inventada', fecha_creacion: FECHA };
const COMPARACION = { ...ITEM, mla_id: 'MLA0000000001', permalink: 'https://example.com/1', lista_sistema: '12 cuotas', campana_ml: '9 cuotas', precio_sistema: 1284500.55, precio_ml: 1184500.55 };
const RECONCILIACION = [
  { ean: EAN, verdict: 'FALTA_PUBLICAR', despublicar: false, tn_matches: [], descripcion: DESCRIPCION, stock: 4 },
  { ean: '7790000000027', verdict: 'MAL_PUBLICADO', despublicar: true, stock: 0, tn_matches: [{ product_id: 1234567, variant_id: 7654321, variant_sku: '7790000000028', product_name: DESCRIPCION, activo: true, published: true }] },
  { ean: '7790000000034', verdict: 'DUPLICADO', despublicar: false, tn_matches: [10, 11].map((product_id) => ({ product_id, variant_id: 1, variant_sku: '7790000000034', activo: true, published: true, tn_admin_url: 'https://example.com/tn' })) },
];

const CONTROL = ['pendiente', 'rma', 'deposito', 'no_baja'].map((estado, i) => ({ id: i + 1, serial_number: `SN-INVENTADO-000${i}`, ean: EAN, producto_desc: DESCRIPCION, numero_caso: `RMA-2026-${i}`, estado, viejo: i === 0, pistoleado_rma_fecha: i ? FECHA : null, pistoleado_depo_fecha: i > 1 ? FECHA : null, created_at: FECHA }));

const FULL = [1, 2, 3].map((id) => ({ producto_item_id: id < 3 ? 1 : 2, ean: id < 3 ? EAN : '7790000000027', descripcion: DESCRIPCION, inventory_id: `INVE0000${id}`, user_product_id: `MLAU00000000${id}`, ventas_full_7d: 7, ventas_full_14d: 14, ventas_full_21d: 21, ventas_full_30d: 30, ventas_colecta_flex_7d: 3, ventas_colecta_flex_30d: 12, stock_erp: 120, unidades_por_caja: 12, stock_full: 8, target: 40, sugerido: 32, override: 24, qty_pm: id === 2 ? 24 : null, pm_ready: id === 2, en_paquete: true, puede_editar_override: id !== 2 }));
const PAQUETE = { id: 5, week_monday: '2026-12-07', status: 'pendiente', lines: [1, 2].map((id) => ({ id, ean: EAN, descripcion: DESCRIPCION, family_id: '123456789012345', inventory_id: `INVE0000${id}`, user_product_id: `MLAU00000000${id}`, qty_pm: 24, qty_export: 24, inbound_id: null })) };
const ENVIO = { inbound_id: 'inventado-0001', human_id: '2026-12-07_inventado-0001', week_monday: '2026-12-07', last_reception_at: FECHA, reception_closed: false };

const RESPUESTAS = [
  [/^\/prearmado$/, PREARMADOS],
  [/^\/prearmado\/\d+$/, PREARMADOS[0]],
  [/^\/prearmado\/componentes\//, { componentes: COMPONENTES, incluye_windows: 'pro' }],
  [/^\/prearmado\/combos\/search$/, [{ item_id: 501, item_code: 'COMBO-INVENTADO-1', item_desc: DESCRIPCION }]],
  [/^\/asignaciones\/items-sin-mla$/, [['3 cuotas', 'Persona Inventada'], ['6 cuotas', 'Persona Inventada'], ['Clásica', 'Tercera Persona']].map(([subtipo, usuario_nombre], i) => ({ id: i + 1, referencia_id: ITEM.item_id, subtipo, usuario_id: 5, usuario_nombre, asignado_por_id: 6, asignado_por_nombre: 'Otra Persona Inventada', fecha_asignacion: FECHA }))],
  [/^\/asignaciones\/usuarios-asignables$/, [{ id: 5, nombre: 'Persona Inventada' }]],
  [/^\/items-sin-mla\/listas-precios$/, LISTAS.map((nombre, i) => ({ prli_id: i + 1, nombre }))],
  [/^\/items-sin-mla\/tiendas-oficiales$/, [{ id: 57997, nombre: 'Tienda inventada' }]],
  [/^\/items-sin-mla\/marcas$/, [{ marca: 'Marca inventada' }]],
  [/^\/items-sin-mla\/items-sin-mla$/, [ITEM, { ...ITEM, item_id: 123457, codigo: '7790000000027' }]],
  [/^\/items-sin-mla\/items-baneados$/, [BANEADO]],
  [/^\/items-sin-mla\/comparacion-listas$/, [COMPARACION]],
  [/^\/items-sin-mla\/anomalias-vinculadas$/, [{ ...ITEM, mla: 'MLA0000000001', related_mla: 'MLA0000000002', reason: 'cross_item', stock_relation: 1, permalink: null }]],
  [/^\/items-sin-mla\/comparacion-baneados$/, [{ ...BANEADO, mla_id: 'MLA0000000001', lista_sistema: '12 cuotas' }]],
  [/^\/tienda-nube-reconcile\/reporte$/, { items: RECONCILIACION, total: 3, verdict_counts: { FALTA_PUBLICAR: 1, MAL_PUBLICADO: 1, DUPLICADO: 1 } }],
  [/^\/tienda-nube-reconcile\/baneados$/, [{ id: 1, ean: EAN, motivo: BANEADO.motivo, usuario_nombre: 'Persona Inventada', fecha_creacion: FECHA }]],
  [/^\/rma-control-deposito\/stats$/, { pendiente: 128, rma: 34, deposito: 2210, no_baja: 5, viejos: 47 }],
  [/^\/rma-control-deposito\/$/, { items: CONTROL, total: 128, total_pages: 3 }],
  [/^\/gestion-full$/, { items: FULL, total: 3, puede_gestor: true, facets: { product: { marcas: ['Marca inventada'], categorias: ['Categoría inventada'], subcategorias: [], pms: [{ id: 5, nombre: 'Persona Inventada' }] } } }],
  [/^\/gestion-full\/unidades-caja\/pendientes$/, { items: FULL.slice(1) }],
  [/^\/gestion-full\/package$/, PAQUETE],
  [/^\/gestion-full\/envios$/, [ENVIO]],
  [/^\/gestion-full\/envios\/./, { ...ENVIO, lines: [{ inventory_id: 'INVE00001', user_product_id: 'MLAU000000001', declared: 24, received: 20, diff: -4 }] }],
];

/** Whatever the page writes: a swipe or a tap on a row must leave it empty. */
let escrituras;
beforeEach(() => {
  escrituras = [];
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    if (config.method !== 'get') escrituras.push(`${config.method} ${ruta}`);
    const data = RESPUESTAS.find(([patron]) => patron.test(ruta))?.[1] ?? [];
    return { data: structuredClone(data), status: 200, statusText: 'OK', headers: {}, config };
  };
});
afterEach(() => vi.restoreAllMocks());

const conDatos = (raiz = document) => [...raiz.querySelectorAll('table')].filter((t) => t.querySelector('tbody tr > td:not([colspan])'));

describe.each([
  [360, 640, 'dark'],
  [390, 844, 'light'],
])('phone %ix%i %s', (ancho, alto, theme) => {
  const foto = (nombre) => shot(`${nombre}-${ancho}`);
  const abrir = async (ui) => {
    await page.viewport(ancho, alto);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    return render(<MemoryRouter>{ui}</MemoryRouter>);
  };
  /** Every table: nothing of a cell runs over the next one, and its last column is reached with the row's name there. */
  const revisarTablas = async (nombre, columnas, raiz) => {
    await expect.poll(() => conDatos(raiz).length).toBe(columnas.length);
    await quieto();
    sinAnchoDeMas();
    await foto(nombre);
    for (const [i, columna] of columnas.entries()) {
      const tabla = conDatos(raiz)[i];
      tabla.querySelectorAll('tbody tr:first-of-type > td:not([colspan])').forEach((td) => {
        if (getComputedStyle(td).textOverflow !== 'ellipsis') expect(td.scrollWidth, td.textContent).toBeLessThanOrEqual(td.clientWidth + 1);
      });
      llegaAlFinal(columna, tabla);
      sinAnchoDeMas();
    }
    await foto(`${nombre}-final`);
  };
  /** A tap on the row's pinned name opens it whole, and writes nothing. */
  const abreFila = async (screen, textos) => {
    const dialogo = screen.getByRole('dialog');
    await expect.element(dialogo).toBeVisible();
    await quieto();
    for (const texto of textos) expect(dialogo.element().textContent).toContain(texto);
    expect(escrituras).toEqual([]);
    return dialogo;
  };
  const cerrar = async (screen) => {
    await screen.getByRole('dialog').getByRole('button', { name: 'Cerrar', exact: true }).click();
    await expect.poll(() => document.querySelector('[role="dialog"]')).toBeNull();
  };
  /** A row of tabs: one line, and its last one is reached by sliding it. */
  const seDesliza = (primera, ultima) => {
    expect(Math.abs(primera.getBoundingClientRect().top - ultima.getBoundingClientRect().top)).toBeLessThanOrEqual(2);
    ultima.scrollIntoView({ inline: 'end', block: 'nearest' });
    seToca(ultima);
    sinAnchoDeMas();
  };
  /** A window: whole on screen, with its buttons in reach. */
  const ventanaEntera = (caja, botones) => {
    const r = caja.getBoundingClientRect();
    expect(r.top).toBeGreaterThanOrEqual(0);
    expect(r.bottom).toBeLessThanOrEqual(alto);
    expect(r.right).toBeLessThanOrEqual(ancho);
    nadaCortado(caja);
    botones.forEach(seToca);
  };

  it('Prearmado: the combos in one sliding line, the table under its code, and a row opens the detail', async () => {
    const screen = await abrir(<Prearmado />);
    await revisarTablas('prearmado', ['Código']);
    const tarjetas = [...document.querySelectorAll('article')];
    expect(tarjetas).toHaveLength(3);
    seDesliza(tarjetas[0].querySelector('span'), tarjetas[2].querySelector('span'));
    await screen.getByRole('cell', { name: 'PRE-2026-1', exact: true }).click();
    await expect.element(screen.getByText('Seriales cargados (1/2)')).toBeInTheDocument();
    const cuerpo = document.querySelector('textarea').closest('[class*="_modal_"]');
    await foto('prearmado-detalle');
    ventanaEntera(cuerpo, [screen.getByRole('button', { name: 'Cerrar', exact: true }).first().element(), screen.getByRole('button', { name: 'Cerrar', exact: true }).last().element()]);
    await revisarTablas('prearmado-seriales', ['Componente'], cuerpo);
    expect(escrituras).toEqual([]);
  });

  it('Nuevo prearmado: the serial goes under its component, as wide as the window', async () => {
    const screen = await abrir(<Prearmado />);
    await screen.getByRole('button', { name: 'Nuevo prearmado' }).click();
    await screen.getByPlaceholder('Código o descripción del combo...').fill('combo');
    await screen.getByRole('button', { name: /COMBO-INVENTADO-1/ }).click();
    const serie = screen.getByPlaceholder('N° de serie').first();
    await expect.element(serie).toBeVisible();
    await quieto();
    await foto('prearmado-nuevo');
    ventanaEntera(document.querySelector('[class*="_modal_"]'), [screen.getByRole('button', { name: 'Guardar prearmado' }).element(), screen.getByRole('button', { name: 'Cancelar' }).element()]);
    expect(serie.element().getBoundingClientRect().width).toBeGreaterThan(ancho * 0.6);
  });

  it('Items sin MLA: its tabs slide, its filters wait in a sheet, and a row opens whole', async () => {
    const screen = await abrir(<ItemsSinMLA />);
    await revisarTablas('items', ['Descripción ↕']);
    seDesliza(screen.getByRole('button', { name: /^Sin MLA/ }).element(), screen.getByRole('button', { name: 'Tienda Nube' }).element());
    await screen.getByRole('cell', { name: new RegExp(DESCRIPCION) }).first().click();
    const fila = await abreFila(screen, [EAN, `NUEVO ${DESCRIPCION}`, '12 cuotas', 'Persona Inventada', 'Asignar listas', 'Agregar a banlist']);
    // One button per assignment: each says whose it is, and of which list.
    for (const nombre of ['Desasignar a Persona Inventada de 3 cuotas', 'Desasignar a Persona Inventada de 6 cuotas', 'Desasignar a Tercera Persona de Clásica']) {
      await expect.element(fila.getByRole('button', { name: nombre, exact: true })).toBeVisible();
    }
    await foto('items-fila');
    await cerrar(screen);
    expect(fila).toBeTruthy();

    // The search stays in sight; the rest is one tap away, and says how many are set.
    await expect.element(screen.getByPlaceholder('Código o descripción')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Solo nuevos' }).query()).toBeNull();
    await screen.getByRole('button', { name: /^Filtros/ }).click();
    const hoja = screen.getByRole('dialog', { name: 'Filtros' });
    await hoja.getByRole('button', { name: 'Todas las marcas' }).click();
    await hoja.getByRole('checkbox', { name: 'Marca inventada' }).click();
    await quieto();
    await foto('items-filtros');
    nadaCortado(hoja.element());
    for (const nombre of ['Lista faltante', 'Stock', 'Tienda oficial', 'Asignación']) expect(hoja.element().textContent).toContain(nombre);
    await hoja.getByRole('button', { name: 'Ver items' }).click();
    await expect.element(screen.getByRole('button', { name: /^Filtros\s*1$/ })).toBeVisible();
    expect(escrituras).toEqual([]);
  });

  it('Items sin MLA: the bar of the ticked rows and its windows fit', async () => {
    const screen = await abrir(<ItemsSinMLA />);
    await screen.getByRole('checkbox').nth(1).click();
    const asignar = screen.getByRole('button', { name: 'Asignar seleccionados' });
    await expect.element(asignar).toBeVisible();
    sinAnchoDeMas();
    asignar.element().scrollIntoView({ block: 'center' });
    seToca(asignar.element());
    seToca(screen.getByRole('button', { name: 'Banear seleccionados' }).element());
    await foto('items-elegidos');
    await screen.getByRole('button', { name: 'Asignar listas' }).first().click();
    await quieto();
    await foto('items-asignar');
    ventanaEntera(document.querySelector('.modal-content'), []);
    const confirmar = screen.getByRole('button', { name: /^Asignar \d+ lista/ });
    confirmar.element().scrollIntoView({ block: 'nearest' });
    seToca(confirmar.element());
    expect(escrituras).toEqual([]);
  });

  it.each([
    ['Banlist', 'Descripción ↕'],
    ['Comparación Listas', 'Descripción ↕'],
    ['Anomalías', 'Descripción ↕'],
    ['Tienda Nube', 'Producto'],
  ])('Items sin MLA, %s: the table slides under its name', async (solapa, columna) => {
    const screen = await abrir(<ItemsSinMLA />);
    await screen.getByRole('button', { name: new RegExp(`^${solapa}`) }).click();
    await revisarTablas(`items-${solapa.split(' ')[0].toLowerCase()}`, [columna]);
  });

  it('Items sin MLA, the comparison banlist and Tienda Nube’s own tabs fit too', async () => {
    const screen = await abrir(<ItemsSinMLA />);
    await screen.getByRole('button', { name: /^Banlist/ }).click();
    await screen.getByRole('button', { name: /^Comparación \(/ }).click();
    await revisarTablas('items-banlist-comparacion', ['MLA ID ↕']);
    await screen.getByRole('button', { name: 'Tienda Nube' }).click();
    await screen.getByRole('tab', { name: /^Banlist/ }).click();
    await revisarTablas('items-tn-banlist', ['EAN']);
    await screen.getByRole('tab', { name: /^Duplicad/ }).click();
    await expect.element(screen.getByTestId('duplicado-group')).toBeVisible();
    await foto('items-tn-duplicados');
    sinAnchoDeMas();
    nadaCortado(screen.getByTestId('duplicado-group').element());
  });

  it('Control Depósito: the table slides under the serial, its tabs slide, and a row opens whole', async () => {
    const screen = await abrir(<ControlDeposito />);
    await revisarTablas('deposito', ['Serie']);
    seDesliza(screen.getByRole('button', { name: /^Todos/ }).element(), screen.getByRole('button', { name: /^No Baja/ }).last().element());
    await screen.getByRole('cell', { name: 'SN-INVENTADO-0000', exact: true }).click();
    await abreFila(screen, [EAN, DESCRIPCION, 'RMA-2026-0', 'Pendiente Viejo', 'No baja']);
    await foto('deposito-fila');
    await cerrar(screen);
    for (const boton of ['Hoy', '7 dias', 'Recargar datos', 'Siguiente']) expect(screen.getByRole('button', { name: boton }).element().getBoundingClientRect().height, boton).toBeGreaterThanOrEqual(39.5);
    await screen.getByRole('button', { name: 'No baja', exact: true }).first().click();
    await quieto();
    await foto('deposito-no-baja');
    ventanaEntera(document.querySelector('[class*="_challengeModal_"]'), [screen.getByRole('button', { name: 'Confirmar No Baja' }).element(), screen.getByRole('button', { name: 'Cancelar' }).element()]);
    expect(escrituras).toEqual([]);
  });

  it('Gestión Full, planning: 18 columns under the description, and the filters in a sheet', async () => {
    const screen = await abrir(<GestionFull />);
    await revisarTablas('full', ['Descripción']);
    seDesliza(screen.getByRole('tab', { name: 'Planificación' }).element(), screen.getByRole('tab', { name: 'Consulta envíos' }).element());
    await screen.getByRole('cell', { name: DESCRIPCION }).first().click();
    await abreFila(screen, [EAN, 'INVE00001', 'Sugerido', 'Override', '24', 'Cerrar']);
    await foto('full-fila');
    await screen.getByRole('dialog').getByRole('button', { name: 'Cerrar', exact: true }).first().click();
    await expect.poll(() => document.querySelector('[role="dialog"]')).toBeNull();
    expect(screen.getByRole('checkbox', { name: 'Solo Listo' }).query()).toBeNull();
    await screen.getByRole('button', { name: /^Filtros/ }).click();
    const hoja = screen.getByRole('dialog', { name: 'Filtros' });
    await hoja.getByRole('checkbox', { name: 'Solo Listo' }).click();
    await hoja.getByRole('button', { name: 'Marca' }).click();
    await quieto();
    await foto('full-filtros');
    nadaCortado(hoja.element());
    await hoja.getByRole('button', { name: 'Ver 3 filas' }).click();
    await expect.element(screen.getByRole('button', { name: /^Filtros\s*1$/ })).toBeVisible();
    expect(escrituras).toEqual([]);
  });

  it.each([
    ['Depósito', 'Descripción'],
    ['Envío', 'Descripción'],
    ['Consulta envíos', 'Human id'],
  ])('Gestión Full, %s: the table slides under its name', async (solapa, columna) => {
    const screen = await abrir(<GestionFull />);
    await screen.getByRole('tab', { name: solapa, exact: true }).click();
    await expect.poll(() => conDatos()[0]?.querySelector('th:nth-child(5)')?.textContent).not.toBe('Full 7d');
    const nombre = `full-${solapa.split(' ')[0].toLowerCase()}`;
    await revisarTablas(nombre, [columna]);
    if (solapa !== 'Consulta envíos') return;
    await screen.getByRole('button', { name: 'Detalle' }).click();
    await revisarTablas(`${nombre}-detalle`, ['Human id', 'Código ML']);
    seToca(screen.getByRole('button', { name: 'Excel ops' }).element());
  });
});

it('a computer keeps the filters on the page, without a sheet', async () => {
  await page.viewport(1366, 768);
  setTheme('light');
  const items = await render(<MemoryRouter><ItemsSinMLA /></MemoryRouter>);
  await expect.element(items.getByRole('button', { name: 'Solo nuevos' })).toBeVisible();
  expect(items.getByRole('button', { name: /^Filtros/ }).query()).toBeNull();
  await items.unmount();
  const full = await render(<MemoryRouter><GestionFull /></MemoryRouter>);
  await expect.element(full.getByRole('checkbox', { name: 'Solo Listo' })).toBeVisible();
  expect(full.getByRole('button', { name: /^Filtros/ }).query()).toBeNull();
});
