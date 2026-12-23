/**
 * Producción and Seguimiento Envíos on a phone (tablas-celular): the column that names the row stays while the table
 * slides, a row's detail fits the screen, and the bar and window of the chosen labels keep their buttons in reach.
 * Real pages and CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularProduccionYSeguimiento.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { llegaAlFinal, quieto, seToca, sinAnchoDeMas } from './celularHelpers';
import api from '../../services/api';
import Produccion from '../../pages/Produccion';
import TabEnviosFlex from '../../components/TabEnviosFlex';
import SeguimientoEnvios from '../../pages/SeguimientoEnvios';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true }) }));
vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ subscribe: () => () => {}, isDegraded: () => false }) }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const LARGO = 'Notebook inventada 15.6" Core i5 16 GB 512 GB SSD con nombre bastante largo';
const varios = (fn, n = 12) => Array.from({ length: n }, (_, i) => fn(i + 1));
const ENVIO = (i) => ({
  shipping_id: `4700000000${i}`, ml_order_id: `20000${i}`, mlreceiver_name: 'Destinatario Inventado Largo', mlstreet_name: 'Calle Inventada', mlstreet_number: '1234', mlzip_code: '1000', mlcity_name: 'Localidad Inventada',
  cordon: 'Cordón 1', ssos_id: 1, ssos_name: 'Preparado', mlstatus: 'ready_to_ship', fecha_envio: '2026-12-23', caja: 'Caja 1', flag_envio: i === 1 ? 'duplicado' : null, retornado: i === 1,
});
const RESPUESTAS = [
  [/\/resumen$/, varios((i) => ({ id: i, item_id: i, item_code: `COD-INV-${i}`, item_desc: LARGO, cantidad: 3, prepara_paquete: 1, ml_logistic_type: 'cross_docking' }))],
  [/\/componentes\/\d+$/, varios((i) => ({ item_id: 90 + i, item_code: `COMP-INV-${i}`, item_desc: LARGO, cantidad: i === 2 ? -1 : 1 }), 3)],
  [/\/tipos-envio$/, ['cross_docking', 'turbo']],
  [/^\/etiquetas-envio$/, varios(ENVIO)],
  [/^\/etiquetas-colecta\/\d+\/items$/, varios((i) => ({ item_code: `COD-INV-${i}`, descripcion: LARGO, cantidad: 1 }), 2)],
  [/^\/etiquetas-colecta$/, varios(ENVIO)],
  [/\/lotes$/, []],
  [/logisticas|transportes|operadores/, varios((i) => ({ id: i, nombre: `Nombre inventado ${i}`, activa: true, activo: true }), 2)],
];

beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  // No request leaves the browser: whatever the page asks for is answered here.
  api.defaults.adapter = async (config) => {
    const data = RESPUESTAS.find(([patron]) => patron.test(config.url.split('?')[0]))?.[1] ?? {};
    return { data, status: 200, statusText: 'OK', headers: {}, config };
  };
});

/** The detail under a row is whole on screen, wherever the table was slid to. */
function detalleEntra(texto) {
  const caja = document.querySelector('table').parentElement;
  for (const izquierda of [0, caja.scrollWidth]) {
    caja.scrollLeft = izquierda;
    const borde = caja.getBoundingClientRect();
    const renglones = [...document.querySelectorAll('td[colspan] *')].filter((e) => e.children.length === 0 && e.textContent.trim());
    expect(renglones.some((e) => e.textContent.includes(texto))).toBe(true);
    for (const e of renglones) {
      expect(e.getBoundingClientRect().left).toBeGreaterThanOrEqual(borde.left);
      expect(e.getBoundingClientRect().right).toBeLessThanOrEqual(borde.right + 1);
    }
  }
  caja.scrollLeft = 0;
}

describe.each([
  [360, 640, 'dark'],
  [390, 844, 'light'],
])('phone %ix%i %s', (ancho, alto, theme) => {
  const abrir = async (ui) => {
    await page.viewport(ancho, alto);
    setTheme(theme);
    const screen = await render(<MemoryRouter>{ui}</MemoryRouter>);
    await expect.poll(() => document.querySelectorAll('tbody tr').length).toBeGreaterThan(5);
    await quieto();
    return screen;
  };
  const boton = (screen, name) => screen.getByRole('button', { name, exact: true }).first();

  it('Producción: the product stays, a row opens whole, and its components fit', async () => {
    const screen = await abrir(<Produccion />);
    sinAnchoDeMas();
    llegaAlFinal('Producto');
    document.querySelector('table').parentElement.scrollLeft = 0;
    await shot(`produccion-${ancho}`);

    document.querySelector('tbody tr td:nth-child(2)').click();
    await expect.element(screen.getByRole('dialog')).toBeVisible();
    await quieto();
    await shot(`produccion-fila-${ancho}`);
    await screen.getByRole('dialog').getByRole('button', { name: 'Expandir componentes' }).click();
    await expect.poll(() => document.querySelector('td[colspan]')).not.toBeNull();
    await quieto();
    detalleEntra('COMP-INV-1');
    await shot(`produccion-componentes-${ancho}`);
  });

  it('Seguimiento, Envíos: the shipping id stays, and the chosen labels can be flagged', async () => {
    const screen = await abrir(<SeguimientoEnvios />);
    sinAnchoDeMas();
    llegaAlFinal('Shipping ID');
    document.querySelector('table').parentElement.scrollLeft = 0;
    await shot(`envios-${ancho}`);

    document.querySelector('tbody input[type="checkbox"]').click();
    await expect.element(boton(screen, 'Flaggear etiquetas seleccionadas')).toBeVisible();
    expect(screen.getByRole('dialog').query()).toBeNull();
    await quieto();
    sinAnchoDeMas();
    ['Flaggear etiquetas seleccionadas', 'Quitar flag de las seleccionadas', 'Marcar como retornado', 'Quitar retornado de las seleccionadas', 'Cancelar selección'].forEach((n) => seToca(boton(screen, n).element()));
    await shot(`envios-barra-${ancho}`);
    await boton(screen, 'Flaggear etiquetas seleccionadas').click();
    await quieto();
    ['Cerrar modal', 'Cancelar', 'Aplicar flag'].forEach((n) => seToca(boton(screen, n).element()));
    await shot(`envios-flag-${ancho}`);
  });

  it('Preparación, Envíos Flex: every button of the chosen labels is in reach, and the list stays in sight', async () => {
    await abrir(<TabEnviosFlex />);
    document.querySelector('tbody input[type="checkbox"]').click();
    await expect.poll(() => document.querySelector('[class*="_selectionBar_"]')).not.toBeNull();
    await quieto();
    const controles = [...document.querySelectorAll('[class*="_selectionBar_"] :is(button, select, input)')].filter((e) => e.getBoundingClientRect().width > 0);
    expect(controles.length).toBeGreaterThan(4);
    expect(document.querySelector('[class*="_selectionBar_"]').getBoundingClientRect().height).toBeLessThan(alto / 2);
    for (const control of controles) {
      control.scrollIntoView({ block: 'nearest' });
      seToca(control);
    }
    await shot(`flex-barra-${ancho}`);
  });

  it('Seguimiento, Check Colecta: the shipping id stays, and a row shows its products whole', async () => {
    const screen = await abrir(<SeguimientoEnvios />);
    await boton(screen, 'Check Colecta').click();
    await expect.element(screen.getByText('Mostrando 12 etiquetas')).toBeInTheDocument();
    await quieto();
    sinAnchoDeMas();
    llegaAlFinal('Shipping ID');
    document.querySelector('table').parentElement.scrollLeft = 0;
    document.querySelector('tbody tr td:nth-child(3)').click();
    await expect.poll(() => document.querySelector('td[colspan]')?.textContent ?? '').toContain('COD-INV-1');
    await quieto();
    detalleEntra('COD-INV-1');
    await shot(`colecta-${ancho}`);
  });
});
