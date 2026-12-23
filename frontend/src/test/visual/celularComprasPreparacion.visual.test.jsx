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

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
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
    return Promise.resolve({ data: [] });
  });
});

const pantalla = async (ancho, alto, theme, children) => {
  await page.viewport(ancho, alto);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  return render(<MemoryRouter>{children}</MemoryRouter>);
};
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
    await Promise.all(document.getAnimations().map((a) => a.finished.catch(() => {})));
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
});

it('on a computer a click on a row opens nothing', async () => {
  const screen = await pantalla(1366, 768, 'light', <PedidosPreparacion />);
  const codigo = screen.getByText('7790000000010');
  await expect.element(codigo).toBeVisible();
  await codigo.click();
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(getComputedStyle(codigo.element().closest('td')).position).toBe('static');
});
