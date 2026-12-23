/**
 * CRM → Llamadas -- the real page, real CSS, real Chromium, with invented people and numbers. Checks the page never
 * scrolls sideways at 1366 and 1920 in both themes and on a phone, that opening a recording does not widen the
 * table, and with `VITE_LLAMADAS_SHOTS_DIR` takes the screenshots.
 *
 *   VITE_LLAMADAS_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/llamadas.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import Llamadas from '../../pages/Llamadas';

const DATOS = vi.hoisted(() => {
  const base = {
    direccion: 'entrante',
    resultado: 'atendida',
    quien: 'Vendedora Demo Uno',
    es_persona: true,
    cuenta_id: 3,
    vinculable: false,
    linea: 'VENTAS (ext. 800)',
    recorrido: ['Preatendedor', 'VENTAS', 'Vendedora Demo Uno'],
    numero: '1123456789',
    otra_punta: null,
    clientes: [{ cust_id: 100, nombre: 'DISTRIBUIDORA DEMOSTRACION DEL SUR SOCIEDAD ANONIMA' }],
    hablado_seg: 1284,
    espera_seg: 27,
    grabada: true,
    suelta: false,
  };
  const filas = [
    {},
    { direccion: 'interna', quien: 'Recepcion', vinculable: true, recorrido: ['Recepcion', 'DEPOSITO'], numero: null, otra_punta: 'DEPOSITO', clientes: [], hablado_seg: 53, espera_seg: 9 },
    { direccion: 'saliente', recorrido: ['Ventas1', 'Vendedora Demo Uno'], numero: '1198765432', clientes: [], hablado_seg: 305, espera_seg: 11 },
    { resultado: 'perdida', quien: 'VENTAS', recorrido: ['Preatendedor', 'VENTAS'], numero: '1155554444', clientes: [], hablado_seg: 0, espera_seg: 42, grabada: false },
    { resultado: 'menu', quien: 'Preatendedor', recorrido: ['Preatendedor'], linea: 'Preatendedor (ext. 900)', numero: null, otra_punta: 'Número privado', clientes: [], hablado_seg: 0, espera_seg: 17, grabada: false },
    { resultado: 'buzon', quien: 'Mi Correo de Voz', recorrido: ['Preatendedor', 'Mi Correo de Voz'], clientes: [{ cust_id: 200, nombre: 'CLIENTE DEMO DOS' }], hablado_seg: 0, espera_seg: 33, grabada: false },
    { direccion: 'saliente', resultado: 'perdida', quien: 'Recepcion', vinculable: true, recorrido: ['Recepcion'], linea: 'Recepcion (ext. 400)', numero: null, otra_punta: 'Sin número informado', clientes: [], hablado_seg: 0, espera_seg: 12, grabada: false, suelta: true },
  ];
  return {
    items: filas.map((f, i) => ({ ...base, ...f, anura_id: i + 1, fecha: `2026-12-22T${17 - i}:0${i}:00Z` })),
    totales: { llamadas: 214, atendidas: 131, perdidas: 52, buzon: 9, menu: 22, sueltas: 1, hablado_seg: 41234, hablado_promedio_seg: 315 },
    actualizacion: {
      leido_hasta: '2026-12-22T12:59:00Z',
      detenida: true,
      cada_minutos: 5,
      diferencias: [{ dia: '2026-12-20', anura: 61, pricing: 59 }],
    },
  };
});

vi.mock('../../services/api', () => ({
  default: {
    get: vi.fn((url) => {
      if (url === '/crm/llamadas') return Promise.resolve({ data: DATOS });
      if (url.endsWith('/grabacion')) return Promise.resolve({ data: silencio() });
      return Promise.resolve({ data: [{ valor: 'p1', nombre: 'Vendedora Demo Uno', tipo: 'persona' }] });
    }),
  },
  rrhhAPI: {},
}));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));

/** Three seconds of silence as a WAV file: a recording the real player can open. */
function silencio() {
  const muestras = 8000 * 3;
  const v = new DataView(new ArrayBuffer(44 + muestras));
  const texto = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  texto(0, 'RIFF');
  v.setUint32(4, 36 + muestras, true);
  texto(8, 'WAVEfmt ');
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, 8000, true);
  v.setUint32(28, 8000, true);
  v.setUint16(32, 1, true);
  v.setUint16(34, 8, true);
  texto(36, 'data');
  v.setUint32(40, muestras, true);
  for (let i = 0; i < muestras; i += 1) v.setUint8(44 + i, 128);
  return new Blob([v.buffer], { type: 'audio/wav' });
}

const SHOTS_DIR = import.meta.env.VITE_LLAMADAS_SHOTS_DIR;
const foto = async (nombre) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/llamadas-${nombre}.png` });
};
const sinDesborde = () => expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);

const abrir = async (width, height, theme) => {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  const screen = await render(
    <MemoryRouter>
      <Llamadas />
    </MemoryRouter>,
  );
  await expect.element(screen.getByText('Número privado')).toBeVisible();
  return screen;
};

describe('Llamadas (visual)', () => {
  beforeEach(() => window.scrollTo(0, 0));

  for (const [width, height] of [
    [1366, 768],
    [1920, 1080],
  ]) {
    for (const theme of ['light', 'dark']) {
      it(`fits ${width} in ${theme}, with a recording open`, async () => {
        // The app's sidebar takes 240px of the window: the page gets the rest.
        const screen = await abrir(width - 240, height, theme);
        const tabla = document.querySelector('table');
        // No name or number is cut in half: only a word longer than its column may break.
        for (const texto of ['1198765432', 'Preatendedor → VENTAS']) {
          const celda = [...document.querySelectorAll('td span')].find((s) => s.textContent === texto);
          expect(celda.scrollWidth).toBeLessThanOrEqual(celda.clientWidth + 1);
        }
        const ancho = tabla.getBoundingClientRect().width;
        expect(tabla.scrollWidth).toBeLessThanOrEqual(tabla.parentElement.clientWidth + 1);
        await screen.getByRole('button', { name: /Escuchar/ }).first().click();
        await expect.element(screen.getByRole('slider', { name: 'Posición' })).toBeVisible();
        expect(tabla.getBoundingClientRect().width).toBe(ancho);
        sinDesborde();
        await foto(`${width}-${theme}`);
      });
    }
  }

  for (const theme of ['light', 'dark']) {
    it(`fits a phone in ${theme}`, async () => {
      const screen = await abrir(390, 844, theme);
      await screen.getByRole('button', { name: /Escuchar/ }).first().click();
      await expect.element(screen.getByRole('slider', { name: 'Posición' })).toBeVisible();
      sinDesborde();
      await foto(`phone-${theme}`);
      document.querySelector('table').scrollIntoView();
      await foto(`phone-tabla-${theme}`);
    });
  }
});
