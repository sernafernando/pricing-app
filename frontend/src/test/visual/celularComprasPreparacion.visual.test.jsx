/**
 * Compras → Depósito and Preparación on a phone (tablas-celular): the page never gets wider than the screen, a table
 * scrolls inside its box with one column pinned, a tap opens the whole row, and a modal's buttons stay on screen. On a
 * computer nothing of this shows. Real pages, real CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularComprasPreparacion.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import PedidosPreparacion from '../../pages/PedidosPreparacion';
import TabRecepcionDeposito from '../../components/compras/TabRecepcionDeposito';
import TabPedidosExport from '../../components/TabPedidosExport';
import ModalNCLocalDetalle from '../../components/compras/ModalNCLocalDetalle';
import TabCheckeoColecta from '../../components/TabCheckeoColecta';
import PanelNCsProveedor from '../../components/compras/_shared/PanelNCsProveedor';
import ModalNCLocal from '../../components/compras/ModalNCLocal';
import ModalOrdenPagoNueva from '../../components/compras/ModalOrdenPagoNueva';
import ModalCheque from '../../components/compras/ModalCheque';
import ModalRemitoManual from '../../components/ModalRemitoManual';
import ModalOrdenPagoDetalle from '../../components/compras/ModalOrdenPagoDetalle';
import topbar from '../../components/TopBar.module.css';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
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

const RESUMEN = Array.from({ length: 12 }, (_, i) => ({
  id: i + 1, item_id: 900 + i, item_code: `77900000000${10 + i}`, item_desc: `Router inventado de doble banda ${i + 1}`,
  cantidad: 3 + i, prepara_paquete: 2, ml_logistic_type: i % 2 ? 'cross_docking' : 'self_service', esta_prearmado: false,
}));
const BANLIST = Array.from({ length: 30 }, (_, i) => ({ id: i + 1, item_id: 5000 + i, motivo: 'Se arma en otro depósito', fecha_creacion: '2026-12-20T12:00:00Z' }));
const PEDIDO = {
  id: 1, numero: 'PC-0001', proveedor_id: 10, proveedor_nombre: 'Distribuidora Inventada Del Sur SRL', estado: 'pagado', numero_factura: 'A-0001-00000001',
  pedidos_documento: 'NP-7781', observaciones: 'Entregar en el portón 3', requiere_envio: true, factura_cargada: true, oc_poh_id: 500, oc_comp_id: 1, oc_bra_id: 1,
  oc_lineas_total: 2, oc_unidades_total: '15.000000', monto: '5000.00', moneda: 'ARS',
};
const LINEA = {
  pod_id: 1001, item_id: 55, item_code: 'SKU-55', item_nombre: 'Memoria inventada de 16 GB', deposito_nombre: 'Depósito Central', pod_qty: '10.000000',
  cantidad_arribada: '0', pendiente_arribo: '10.000000', oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 500,
};

const PENDIENTE = {
  soh_id: 880001, comp_id: 1, bra_id: 7, cust_id: 44, nombre_cliente: 'Cliente Inventado', total_items: 5, soh_cd: '2026-12-20T15:18:39', soh_deliverydate: '2026-12-24T00:00:00',
  soh_mlguia: null, codigo_envio_interno: 'INT-1', tiendanube_number: '5512', items: [{ item_id: 11, cantidad: 5, item_desc: 'Router inventado', item_code: 'SKU11' }],
};
const IMPUTACION = {
  id: 1000, destino_id: 7, destino_tipo: 'pedido_compra', destino_descripcion: 'Pedido PC-0001 de Distribuidora Inventada Del Sur SRL', monto_imputado: '1250000.50', moneda_imputada: 'ARS',
  created_at: '2026-12-22T14:30:00Z', es_reversal: false,
};
const DOCUMENTO = {
  id: 1, numero: 'DOC-0001', empresa_nombre: 'Empresa Inventada', proveedor_nombre: 'Distribuidora Inventada Del Sur SRL', moneda: 'ARS', monto: '5000000.00', monto_total: '5000000.00',
  saldo_pendiente: '100.00', estado: 'pendiente', modo_imputacion: 'especifico', motivo: 'Devolución de mercadería', observaciones: 'Texto inventado. '.repeat(40), created_at: '2026-12-22T14:30:00Z',
  fecha_emision: '2026-12-22', eventos: [], imputaciones: Array.from({ length: 8 }, (_, i) => ({ ...IMPUTACION, id: 1000 + i })),
};

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  api.post.mockResolvedValue({ data: {} });
  api.get.mockImplementation((url) => {
    if (url.startsWith('/pedidos-preparacion/resumen')) return Promise.resolve({ data: RESUMEN });
    if (url === '/pedidos-preparacion/estadisticas')
      return Promise.resolve({ data: { total_items: 128, total_unidades: 1450, total_paquetes: 640, por_tipo_envio: [{ tipo: 'cross_docking', unidades: 900, paquetes: 400 }], ultima_actualizacion: '2026-12-23T12:00:00Z' } });
    if (url.includes('banlist')) return Promise.resolve({ data: BANLIST });
    if (url === '/administracion/compras/pedidos') return Promise.resolve({ data: { items: [PEDIDO, { ...PEDIDO, id: 2, numero: 'PC-0002' }], total: 2 } });
    if (url.endsWith('/arribo-progreso')) return Promise.resolve({ data: { pedido_id: 1, estado: 'pagado', requiere_envio: true, arribo_en_curso: false, lineas: [LINEA, { ...LINEA, pod_id: 1002 }] } });
    if (url.startsWith('/pedidos-local?')) return Promise.resolve({ data: [PENDIENTE] });
    if (url === '/pedidos-local/estadisticas') return Promise.resolve({ data: { total_pedidos: 1 } });
    if (url === '/etiquetas-colecta') return Promise.resolve({ data: [{ shipping_id: '45000000001', mlstatus: 'ready_to_ship', items: [] }] });
    if (url.endsWith('/ncs-locales/disponibles')) return Promise.resolve({ data: [{ id: 5, numero: 'NC-0005', moneda: 'ARS', monto: '900.00', saldo_pendiente: '900.00' }] });
    if (/\/(ncs-locales|ordenes-pago)\/1$/.test(url)) return Promise.resolve({ data: DOCUMENTO });
    return Promise.resolve({ data: [] });
  });
});

const pantalla = async (ancho, alto, theme, children) => {
  await page.viewport(ancho, alto);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  return render(<MemoryRouter>{children}</MemoryRouter>);
};
/** Where the room of an element's children ends, without its padding. */
const contenido = (el) => el.getBoundingClientRect().right - parseFloat(getComputedStyle(el).paddingRight);
/** Every entrance animation is over (a spinner never ends: it does not count). */
const quieto = () => Promise.all(document.getAnimations().filter((a) => a.effect.getComputedTiming().endTime !== Infinity).map((a) => a.finished.catch(() => {})));
/** The windows on screen: what covers it whole, counted once each (a window inside another one is the same tap's). */
const ventanas = () => {
  const capas = [...document.body.querySelectorAll('*')].filter((e) => {
    const r = e.getBoundingClientRect();
    return getComputedStyle(e).position === 'fixed' && r.width >= window.innerWidth && r.height >= window.innerHeight;
  });
  return capas.filter((e) => !capas.some((otra) => otra !== e && otra.contains(e)));
};
/** The app's top bar as it is on a phone: the layer a window must cover. */
const Barra = () => <header className={topbar.topbar} style={{ left: 0 }}>Barra</header>;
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

describe.each([
  [360, 640, 'light'],
  [390, 844, 'light'],
  [390, 844, 'dark'],
])('on a phone, %ix%i (%s)', (ancho, alto, theme) => {
  it('Preparación: fits, its table slides with the product pinned, and a tap opens the row', async () => {
    const screen = await pantalla(ancho, alto, theme, <PedidosPreparacion />);
    const codigo = screen.getByText('7790000000010');
    await expect.element(codigo).toBeVisible();
    sinAnchoDeMas();
    await shot(`preparacion-${ancho}-${theme}`);

    const caja = codigo.element().closest('table').parentElement;
    caja.scrollLeft = caja.scrollWidth;
    expect(caja.scrollLeft).toBeGreaterThan(100);
    expect(codigo.element().closest('td').offsetWidth).toBeLessThanOrEqual(ancho * 0.45); // the rest of the row is seen beside it
    expect(Math.abs(codigo.element().closest('td').getBoundingClientRect().left - caja.getBoundingClientRect().left)).toBeLessThan(3);
    codigo.element().scrollIntoView({ block: 'center' });
    await shot(`preparacion-corrida-${ancho}-${theme}`);

    await codigo.click();
    const hoja = screen.getByRole('dialog');
    await expect.element(hoja.getByText('self_service')).toBeVisible();
    await expect.element(hoja.getByRole('button', { name: /Pre-armar/ })).toBeVisible();
    await shot(`preparacion-fila-${ancho}-${theme}`);
  });

  it('Preparación: the modals keep every button on screen', async () => {
    const screen = await pantalla(ancho, alto, theme, <PedidosPreparacion />);
    await screen.getByRole('button', { name: /Banlist/ }).click();
    await expect.element(screen.getByText('5000', { exact: true })).toBeVisible();
    seToca(screen.getByRole('button', { name: 'Cerrar' }).element());
    seToca(screen.getByRole('button', { name: '×' }).element());
    seToca(screen.getByText('5000', { exact: true }).element());
    await shot(`banlist-${ancho}-${theme}`);
    // The row's sheet opens over the modal, and its action is the row's.
    await screen.getByText('5000', { exact: true }).click();
    seToca(screen.getByRole('dialog').getByRole('button', { name: /Quitar/ }).element());
    await shot(`banlist-fila-${ancho}-${theme}`);
    await screen.getByRole('dialog').getByRole('button', { name: 'Cerrar' }).click();
    await expect.element(screen.getByText('Productos Baneados', { exact: false })).toBeVisible();
    await screen.getByRole('button', { name: 'Cerrar' }).click();

    await screen.getByRole('button', { name: /Corregir \^LH/ }).click();
    const procesar = screen.getByRole('button', { name: 'Procesar y descargar' });
    await expect.element(procesar).toBeVisible();
    await quieto();
    seToca(screen.getByRole('button', { name: 'Cerrar modal' }).element());
    procesar.element().scrollIntoView();
    seToca(procesar.element());
    sinAnchoDeMas();
    await shot(`lh-${ancho}-${theme}`);
  });

  it('Compras → Depósito: every button of a pedido is on screen', async () => {
    const screen = await pantalla(ancho, alto, theme, <TabRecepcionDeposito />);
    const retiro = screen.getByRole('button', { name: 'Coordinar retiro para pedido #PC-0001' });
    await expect.element(retiro).toBeVisible();
    sinAnchoDeMas();
    retiro.element().scrollIntoView({ block: 'center' });
    seToca(retiro.element());
    seToca(screen.getByRole('button', { name: 'Documentos del pedido #PC-0001' }).element());
    await shot(`deposito-${ancho}-${theme}`);

    await screen.getByRole('button', { name: /^#PC-0001/ }).click();
    await expect.element(screen.getByText('SKU-55').first()).toBeVisible();
    sinAnchoDeMas();
    await shot(`deposito-abierto-${ancho}-${theme}`);
  });

  it('Pedidos Pendientes: a tap on any cell of a row opens one window, the order', async () => {
    const screen = await pantalla(ancho, alto, theme, <TabPedidosExport />);
    await expect.element(screen.getByText('GBP: 880001', { exact: true })).toBeVisible();
    const celdas = () => [...document.querySelectorAll('tbody tr')[0].cells];
    let abiertas = 0;
    for (let i = 0; i < celdas().length; i++) {
      celdas()[i].click();
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      expect(ventanas().length, `cell ${i + 1}`).toBeLessThanOrEqual(1);
      if (ventanas().length === 0) continue;
      abiertas++;
      await expect.element(screen.getByRole('heading', { name: 'Pedido GBP: 880001' })).toBeVisible();
      seToca(ventanas()[0].querySelector('[aria-label="Cerrar modal"]'));
      const card = ventanas()[0].firstElementChild;
      expect(card.scrollWidth, 'the card needs no sideways scroll').toBeLessThanOrEqual(card.clientWidth);
      if (abiertas === 1) await shot(`pedido-pendiente-${ancho}-${theme}`);
      ventanas()[0].querySelector('[aria-label="Cerrar modal"]').click();
      await expect.poll(() => ventanas().length).toBe(0);
    }
    expect(abiertas).toBe(7);
    expect(screen.getByText(/Tocá una fila/).query()).toBeNull();
  });

  it('Checkeo Colecta: moving the ticked labels opens over their bar, whole, and the bar stays usable', async () => {
    const screen = await pantalla(ancho, alto, theme, <TabCheckeoColecta />);
    await expect.poll(() => document.querySelector('tbody input[type="checkbox"]')).toBeTruthy();
    document.querySelector('tbody input[type="checkbox"]').click();
    const mover = screen.getByRole('button', { name: 'Mover etiquetas seleccionadas a otra colecta' });
    await expect.element(mover).toBeVisible();
    await quieto();
    const barra = ['Mover etiquetas seleccionadas a otra colecta', 'Borrar etiquetas seleccionadas'].map((n) => document.querySelector(`[aria-label="${n}"]`));
    barra.forEach(seToca);
    mover.element().click();
    await expect.element(screen.getByRole('button', { name: 'Mover 1' })).toBeVisible();
    await shot(`mover-${ancho}-${theme}`);
    seToca(screen.getByRole('button', { name: 'Mover 1' }).element());
    const menu = screen.getByText('Fecha colecta destino').element().parentElement.parentElement.getBoundingClientRect();
    expect(menu.left).toBeGreaterThanOrEqual(0);
    expect(menu.right).toBeLessThanOrEqual(ancho);
    expect(menu.bottom).toBeLessThanOrEqual(barra[0].getBoundingClientRect().top);
  });

  it('NCs of a supplier: the column that names the NC stays pinned', async () => {
    await pantalla(ancho, alto, theme, <PanelNCsProveedor mode="aplicar" proveedorId={10} opMoneda="ARS" onAplicar={() => {}} />);
    document.querySelector('button').click(); // it starts folded
    await expect.poll(() => document.querySelector('tbody td')).toBeTruthy();
    const fijas = [...document.querySelectorAll('thead th')].filter((th) => getComputedStyle(th).position === 'sticky').map((th) => th.textContent);
    expect(fijas).toEqual(['NC']);
  });

  it.each([
    ['nc-nueva', <ModalNCLocal key="1" empresas={[]} onClose={() => {}} />],
    ['op-nueva', <ModalOrdenPagoNueva key="2" empresas={[]} onClose={() => {}} />],
    ['cheque', <ModalCheque key="3" onClose={() => {}} />],
    ['remito-manual', <ModalRemitoManual key="4" isOpen onClose={() => {}} />],
  ])('form %s: title and X over the top bar, and every field whole and apart from the others', async (nombre, ventana) => {
    await pantalla(ancho, alto, theme, <><Barra />{ventana}</>);
    await expect.poll(() => ventanas()[0]?.querySelectorAll('input, select, textarea').length).toBeGreaterThan(3);
    await quieto();
    const capa = ventanas()[0];
    seToca([...capa.querySelectorAll('h1, h2, h3, [class*="itle"]')].at(0));
    seToca(capa.querySelector('button[aria-label^="Cerrar"]'));
    const campos = [...capa.querySelectorAll('input:not([type="checkbox"], [type="radio"]), select, textarea')].filter((c) => c.getClientRects().length);
    for (const campo of campos) {
      const r = campo.getBoundingClientRect();
      const cual = campo.placeholder || campo.id || campo.name || campo.className;
      expect(r.right, cual).toBeLessThanOrEqual(contenido(campo.parentElement) + 1);
      const encima = campos.filter((o) => o !== campo && o.getBoundingClientRect().left > r.left && o.getBoundingClientRect().left < r.right - 1 && o.getBoundingClientRect().top < r.bottom - 1 && o.getBoundingClientRect().bottom > r.top + 1);
      expect(encima, cual).toHaveLength(0);
    }
    await shot(`${nombre}-${ancho}-${theme}`);
  });

  it.each([
    ['OP', <ModalOrdenPagoDetalle key="op" op={{ id: 1 }} onClose={() => {}} />, 'Reversal'],
    ['NC', <ModalNCLocalDetalle key="nc" ncId={1} onClose={() => {}} />, 'Reversal'],
  ])('Compras, detail of a %s: title and X over the top bar, and the last column in reach', async (nombre, ventana, ultima) => {
    await pantalla(ancho, alto, theme, <><Barra />{ventana}</>);
    const columna = () => [...document.querySelectorAll('th')].find((th) => th.textContent === ultima);
    await expect.poll(columna).toBeTruthy();
    await quieto();
    const capa = ventanas()[0];
    seToca(capa.querySelector('h1, h2, h3'));
    seToca(capa.querySelector('button[aria-label^="Cerrar"], button[title^="Cerrar"], [class*="modalCloseBtn"]'));
    await shot(`detalle-${nombre}-${ancho}-${theme}`);
    const tabla = columna().closest('table').parentElement;
    tabla.scrollIntoView({ block: 'center' });
    tabla.scrollLeft = tabla.scrollWidth;
    const r = columna().getBoundingClientRect();
    expect(r.right).toBeLessThanOrEqual(tabla.getBoundingClientRect().right + 1);
    seToca(columna());
    await shot(`detalle-${nombre}-tabla-${ancho}-${theme}`);
  });
});

it('on a computer a click on a row opens nothing', async () => {
  const screen = await pantalla(1366, 768, 'light', <PedidosPreparacion />);
  const codigo = screen.getByText('7790000000010');
  await expect.element(codigo).toBeVisible();
  await codigo.click();
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(getComputedStyle(codigo.element().closest('td')).position).toBe('static');
});
