/**
 * Envíos Flex and Checkeo Colecta: printing a label again says it is the kept copy. Real CSS in Chromium at 1440, both themes, invented data.
 *   VITE_REIMPRIMIR_COPIA_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/reimprimirCopia.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import TabEnviosFlex from '../../components/TabEnviosFlex';
import TabCheckeoColecta from '../../components/TabCheckeoColecta';
import api from '../../services/api';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true }),
}));
vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ subscribe: () => () => {}, isDegraded: () => false }) }));
vi.mock('../../services/zebraPrint', () => ({ printZpl: vi.fn(async () => ({ method: 'zebra', success: true })) }));

const SHOTS_DIR = import.meta.env.VITE_REIMPRIMIR_COPIA_SHOTS_DIR;
const foto = (nombre) => SHOTS_DIR && page.screenshot({ path: `${SHOTS_DIR}/${nombre}.png` });
const envio = (i) => ({
  shipping_id: `4700000000${i}`, ml_order_id: `20000${i}`, mlreceiver_name: 'Destinatario Inventado', mlstreet_name: 'Calle Inventada',
  mlstreet_number: '1234', mlzip_code: '1000', mlcity_name: 'Localidad Inventada', cordon: 'Cordón 1', ssos_name: 'Preparado',
  mlstatus: i === 1 ? 'shipped' : 'ready_to_ship', fecha_envio: '2026-12-28', es_manual: false,
});

beforeEach(() => {
  window.localStorage.setItem('token', 'x');
  // No request leaves the browser: whatever the page asks for is answered here.
  api.defaults.adapter = async (config) => {
    const url = config.url.split('?')[0];
    const lista = /^\/etiquetas-(envio|colecta)$/.test(url) ? [1, 2, 3].map(envio) : [];
    const data = url.endsWith('/etiqueta') ? { ok: true, zpl: 'COPIA', copia: true } : lista;
    return { data, status: 200, statusText: 'OK', headers: {}, config };
  };
});

describe.each(['light', 'dark'])('reprint from the kept copy (%s)', (theme) => {
  it('Envíos Flex says it is the copy', async () => {
    setTheme(theme);
    await page.viewport(1440, 800);
    const screen = await render(<TabEnviosFlex />);
    const boton = screen.getByRole('button', { name: 'Imprimir etiqueta 47000000001' });
    await expect.element(boton).toBeInTheDocument();
    boton.element().scrollIntoView({ inline: 'end', block: 'nearest' });
    await boton.click();
    const aviso = screen.getByText('Etiqueta 47000000001 enviada a la impresora. Es la copia guardada.');
    await expect.element(aviso).toBeVisible();
    const caja = aviso.element().getBoundingClientRect();
    expect(caja.right).toBeLessThanOrEqual(1440);
    expect(caja.bottom).toBeLessThanOrEqual(800);
    await foto(`envios-flex-copia-${theme}`);
  });

  it('Checkeo Colecta has Reimprimir in each row, on one line, and says it is the copy', async () => {
    setTheme(theme);
    await page.viewport(1440, 800);
    const screen = await render(<TabCheckeoColecta />);
    const boton = screen.getByRole('button', { name: 'Reimprimir etiqueta 47000000001' });
    await expect.element(boton).toBeVisible();
    expect(boton.element().getBoundingClientRect().height).toBeLessThanOrEqual(36);
    expect(boton.element().getBoundingClientRect().right).toBeLessThanOrEqual(1440);
    await boton.click();
    await expect.element(screen.getByText('Etiqueta 47000000001 enviada a la impresora. Es la copia guardada.')).toBeVisible();
    await foto(`checkeo-colecta-reimprimir-${theme}`);
  });
});
