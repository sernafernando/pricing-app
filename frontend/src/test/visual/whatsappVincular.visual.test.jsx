/**
 * Linking a phone (owner 28/12) in real Chromium, at 1440 and 390, light and dark: the notice keeps the inbox inside
 * the screen, and the window with the QR fits. Demo data only; the QR is a plain square, it links nothing.
 *
 *   VITE_WHATSAPP_VINCULAR_SHOTS_DIR=<dir> ... whatsappVincular   (also saves screenshots)
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import WhatsappBandeja from '../../pages/WhatsappBandeja';
import layout from '../../components/AppLayout.module.css';
import marco from '../../components/whatsappBandeja/WhatsappBandeja.module.css';
import api from '../../services/api';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (c) => c.startsWith('whatsapp.'), tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));

const DIR = import.meta.env.VITE_WHATSAPP_VINCULAR_SHOTS_DIR;
const PUNTO = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';
const LINEA = { phone_id: 2, linea: 'Línea de Carla', compartida: false, propia: true, aviso: true, ultimos4: '0860', estado: 'desvinculada', puede: true };
const CHAT = { chat_id: 1, telefono: '5491100000142', nombre: 'Martín', phone_id: 2, linea: 'Línea de Carla', estado: 'vinculado', volvio_a_escribir: false, ultimo_mensaje: '2026-12-28T13:42:00Z', sin_responder_desde: null, ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen stock?', tiene_media: false, eliminado: false }, cust_id: 100, cliente: 'Electricidad Demo SRL', vendedor: null };

let paso;
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'put').mockImplementation((u, b) => Promise.resolve({ data: b }));
  vi.spyOn(api, 'delete').mockResolvedValue({ data: {} });
  vi.spyOn(api, 'post').mockImplementation(() => Promise.resolve({ data: { linea: 'Línea de Carla', ultimos4: '0860', ...paso } }));
  vi.spyOn(api, 'get').mockImplementation((url) => {
    const data = {
      '/whatsapp/vinculacion': [LINEA, { ...LINEA, phone_id: 1, linea: 'Ventas general', compartida: true, propia: false, ultimos4: null, estado: 'falta_numero' }, { ...LINEA, phone_id: 3, linea: 'Línea de Ana', propia: false, ultimos4: null }],
      '/whatsapp/chats': { items: [CHAT], total: 1, conteos: { todos: 1, mios: 1, sin_responder: 0, por_vincular: 0, internos: 0 }, lineas: [{ phone_id: 2, linea: 'Línea de Carla' }], carpetas: [] },
      '/whatsapp/carpetas': [],
      '/whatsapp/etiquetas': [],
    }[url];
    return Promise.resolve({ data: data ?? {} });
  });
});

describe.each([
  [1440, 900, 'light'],
  [1440, 900, 'dark'],
  [390, 844, 'light'],
  [390, 844, 'dark'],
])('%i x %i %s', (ancho, alto, tema) => {
  const foto = async (nombre) => {
    await new Promise((r) => setTimeout(r, 300));
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(ancho);
    if (DIR) await page.screenshot({ path: `${DIR}/${nombre}-${ancho}-${tema}.png` });
  };
  const abrir = async () => {
    await page.viewport(ancho, alto);
    setTheme(tema);
    document.body.style.margin = '0';
    document.body.style.background = 'var(--cf-bg-app)';
    document.documentElement.style.setProperty('--cf-topbar-height', '56px');
    render(
      <MemoryRouter initialEntries={['/whatsapp']}>
        <main className={layout.mainContent}>
          <WhatsappBandeja />
        </main>
      </MemoryRouter>,
    );
    await expect.element(page.getByText('Tu celular se desvinculó de Pricing.')).toBeVisible();
    await expect.element(page.getByText('Electricidad Demo SRL').first()).toBeVisible();
  };

  it('the notices take their room from the inbox, not from the screen', async () => {
    await abrir();
    const caja = document.querySelector(`.${marco.marco}`).getBoundingClientRect();
    const bandeja = document.querySelector(`.${marco.bandeja}`).getBoundingClientRect();
    expect(Math.round(caja.height)).toBe(alto - 56);
    expect(bandeja.bottom).toBeLessThanOrEqual(caja.bottom + 1);
    expect(bandeja.top).toBeGreaterThan(caja.top + 40);
    await foto('aviso');
  });

  it.each([
    ['qr', { paso: 'qr', qr: PUNTO }, 'Esperando que lo escanees. El código se renueva solo.'],
    ['vencido', { paso: 'vencido' }, 'El código venció'],
    ['vinculado', { paso: 'vinculada' }, 'Celular vinculado'],
    ['otro-numero', { paso: 'otro_numero', escaneado4: '0907' }, 'Ese celular tiene otro número'],
    ['clave', { paso: 'passkey' }, 'WhatsApp pide una clave de acceso'],
  ])('the window: %s', async (nombre, dato, texto) => {
    paso = dato;
    await abrir();
    await page.getByRole('button', { name: /^Vincular celular/ }).first().click();
    await expect.element(page.getByText(texto)).toBeVisible();
    await foto(nombre);
  });

  it('the window asks for the number of a line without it', async () => {
    await abrir();
    await page.getByRole('button', { name: 'Vincular celular: Ventas general' }).click();
    await expect.element(page.getByLabelText('Número del celular de Ventas general')).toBeVisible();
    await foto('numero');
    const conflicto = 'Ese número ya es el de Línea de Ana: no puede estar en dos líneas';
    vi.spyOn(api, 'post').mockRejectedValue({ response: { status: 409, data: { codigo: 'numero_existente', detail: conflicto } } });
    await page.getByLabelText('Número del celular de Ventas general').fill('11 0000-0860');
    await page.getByRole('button', { name: 'Seguir' }).click();
    await expect.element(page.getByText(conflicto)).toBeVisible();
    await foto('numero-repetido');
  });
});
