/**
 * CRM → Actividad del equipo -- the real page, real CSS, real Chromium, with invented sellers and days. Checks the
 * table never widens the page in both themes and on a phone (it scrolls inside its container), and with
 * `VITE_CRM_EQUIPO_SHOTS_DIR` takes the screenshots.
 *
 *   VITE_CRM_EQUIPO_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/crmEquipo.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import CrmEquipo from '../../pages/CrmEquipo';

const EQUIPO = vi.hoisted(() => {
  const cero = {
    conversaciones: 0,
    contactos_efectivos: 0,
    prospectos_nuevos: 0,
    cotizaciones: 0,
    seguimientos: 0,
    incidentes: 0,
    sin_clasificar: 0,
    requerian_respuesta: 0,
    respondidas: 0,
    sin_responder: 0,
    mediana_respuesta_whatsapp_min: null,
    mediana_respuesta_mail_min: null,
    nuevos_clientes: 0,
    conversiones: 0,
  };
  const cargado = (fecha, extra) => ({ ...cero, fecha, estado: 'cargado', segmento: 'CORPO', reuniones: 1, emails: 3, llamadas: 6, ...extra });
  return {
    desde: '2026-12-07',
    hasta: '2026-12-10',
    vendedores: [
      {
        usuario_id: 1,
        nombre: 'Vendedora Demo Uno',
        sm_id: 31,
        dias: [
          cargado('2026-12-07', { conversaciones: 5, contactos_efectivos: 3, cotizaciones: 2, mediana_respuesta_whatsapp_min: 9.5, mediana_respuesta_mail_min: 140, nuevos_clientes: 1, conversiones: 1 }),
          cargado('2026-12-08', { conversaciones: 3, sin_clasificar: 2, sin_responder: 1, mediana_respuesta_whatsapp_min: 22 }),
          { ...cero, fecha: '2026-12-09', estado: 'sin_cargar', llamadas: 2, sin_clasificar: 2 },
        ],
      },
      {
        usuario_id: 2,
        nombre: 'Vendedor Demo Dos',
        sm_id: 32,
        dias: [
          { ...cero, fecha: '2026-12-07', estado: 'cargado', segmento: 'CF', reuniones: 0, emails: 1, llamadas: null, conversaciones: 8, seguimientos: 4, mediana_respuesta_whatsapp_min: 41.5 },
          { ...cero, fecha: '2026-12-08', estado: 'sin_cargar', llamadas: null },
        ],
      },
    ],
    equipo: [
      { fecha: '2026-12-07', mediana_respuesta_whatsapp_min: 25.5, mediana_respuesta_mail_min: 140, mail_respondidos_sin_asignar: 2, mediana_respuesta_mail_sin_asignar_min: 75 },
      { fecha: '2026-12-08', mediana_respuesta_whatsapp_min: 22, mediana_respuesta_mail_min: null, mail_respondidos_sin_asignar: 0, mediana_respuesta_mail_sin_asignar_min: null },
    ],
  };
});

vi.mock('../../services/api', () => ({ default: { get: vi.fn(() => Promise.resolve({ data: EQUIPO })) } }));

const SHOTS_DIR = import.meta.env.VITE_CRM_EQUIPO_SHOTS_DIR;

const abrir = async ({ width = 1440, height = 900, theme = 'light' } = {}) => {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  const screen = await render(<CrmEquipo />);
  await expect.element(screen.getByRole('cell', { name: 'Vendedor Demo Dos' }).first()).toBeVisible();
  return screen;
};

describe('CRM Actividad del equipo (visual)', () => {
  beforeEach(() => window.scrollTo(0, 0));

  for (const theme of ['light', 'dark']) {
    it(`fits the window in ${theme}`, async () => {
      await abrir({ theme });
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/crm-equipo-${theme}.png` });
    });
  }

  it('fits a phone', async () => {
    await abrir({ width: 390, height: 844 });
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/crm-equipo-phone.png` });
  });
});
