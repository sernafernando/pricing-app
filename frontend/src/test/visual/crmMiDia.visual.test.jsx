/**
 * CRM → Mi día -- the real page, real CSS, real Chromium, with an invented day (demo contacts and numbers). Checks the
 * list fits the window in both themes and on a phone, and with `VITE_CRM_MIDIA_SHOTS_DIR` takes the screenshots.
 *
 *   VITE_CRM_MIDIA_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/crmMiDia.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import CrmMiDia from '../../pages/CrmMiDia';

const DIA = vi.hoisted(() => ({
  fecha: '2026-12-10',
  estado: 'cargado',
  segmento: 'CORPO',
  reuniones: 1,
  emails: 4,
  observaciones: 'Visita a un distribuidor de demo',
  llamadas: 3,
  conversaciones: 4,
  contactos_efectivos: 2,
  prospectos_nuevos: 1,
  cotizaciones: 1,
  seguimientos: 0,
  incidentes: 0,
  sin_clasificar: 3,
  requerian_respuesta: 3,
  respondidas: 2,
  sin_responder: 1,
  mediana_respuesta_whatsapp_min: 14.5,
  mediana_respuesta_mail_min: 95,
}));
const base = { atendida: true, clasificable: true, pendiente: false, tipo: null };
const ITEMS = vi.hoisted(() => ({ editable: true, items: [] }));
ITEMS.items = [
  { ...base, origen: 'llamada', id: 1, hora: '2026-12-10T12:02:00Z', contacto: '5491100000001', direccion: 'IN', tipo: 'contacto_efectivo' },
  { ...base, origen: 'llamada', id: 2, hora: '2026-12-10T13:40:00Z', contacto: '5491100000002', direccion: 'OUT', pendiente: true },
  { ...base, origen: 'llamada', id: 3, hora: '2026-12-10T15:15:00Z', contacto: '5491100000003', direccion: 'IN', atendida: false, clasificable: false },
  { ...base, origen: 'whatsapp', id: 11, hora: '2026-12-10T12:30:00Z', contacto: 'Distribuidora Demo SRL', requiere_respuesta: true, respondida: true, minutos_respuesta: 9, tipo: 'cotizacion' },
  { ...base, origen: 'whatsapp', id: 12, hora: '2026-12-10T14:10:00Z', contacto: 'Estudio Ficticio', requiere_respuesta: true, respondida: true, minutos_respuesta: 20, pendiente: true },
  { ...base, origen: 'whatsapp', id: 13, hora: '2026-12-10T16:45:00Z', contacto: 'Cliente Inventado', atendida: false, clasificable: false, requiere_respuesta: true, respondida: false, pendiente: true },
  { ...base, origen: 'whatsapp', id: 14, hora: null, contacto: 'Prospecto de prueba', requiere_respuesta: false, respondida: false, tipo: 'prospecto_nuevo' },
];

vi.mock('../../services/api', () => ({
  default: {
    get: vi.fn((url) => Promise.resolve({ data: url.endsWith('/items') ? { fecha: '2026-12-10', ...ITEMS } : DIA })),
    put: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

// The seller's own day: no team selector (that needs crm.ver_equipo).
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => p === 'crm.cargar_actividad' }) }));
vi.mock('../../store/authStore', () => ({ useAuthStore: (elegir) => elegir({ user: { id: 3 } }) }));

const SHOTS_DIR = import.meta.env.VITE_CRM_MIDIA_SHOTS_DIR;

const abrir = async ({ width = 1440, height = 900, theme = 'light' } = {}) => {
  await page.viewport(width, height);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  const screen = await render(<CrmMiDia />);
  await expect.element(screen.getByText('Cliente Inventado')).toBeVisible();
  return screen;
};

describe('CRM Mi día (visual)', () => {
  beforeEach(() => window.scrollTo(0, 0));

  for (const theme of ['light', 'dark']) {
    it(`fits the window in ${theme}`, async () => {
      await abrir({ theme });
      expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
      if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/crm-mi-dia-${theme}.png` });
    });
  }

  it('fits a phone', async () => {
    await abrir({ width: 390, height: 844 });
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/crm-mi-dia-phone.png` });
  });
});
