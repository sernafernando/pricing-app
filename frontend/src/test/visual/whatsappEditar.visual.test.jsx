/**
 * Editing a sent message (owner 28/12) in real Chromium, at 1440 and 390, light and dark: the pencil, the box that
 * takes the place of the reply box, and "Editado". Demo data only.
 *
 *   VITE_WHATSAPP_EDITAR_SHOTS_DIR=<dir> ... whatsappEditar   (also saves screenshots)
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import WhatsappBandeja from '../../pages/WhatsappBandeja';
import layout from '../../components/AppLayout.module.css';
import api from '../../services/api';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (c) => c.startsWith('whatsapp.'), tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));

const DIR = import.meta.env.VITE_WHATSAPP_EDITAR_SHOTS_DIR;
const VIEJO = 'Quedan 8. Podés pasar hasta las 17.';
const NUEVO = 'Quedan 8. Podés pasar hasta las 18.';
const min = (n) => new Date(Date.now() + n * 60000).toISOString();
const msj = (e) => ({ de_mi: false, tipo: 'conversation', texto: null, ack: null, tiene_media: false, media_tipo: null, media_bytes: null, editado: false, eliminado: false, cita: null, editable_hasta: null, ...e });
const CHAT = { chat_id: 1, telefono: '5491100000142', nombre: 'Martín', phone_id: 2, linea: 'Línea de Carla', estado: 'vinculado', volvio_a_escribir: false, ultimo_mensaje: min(-2), sin_responder_desde: null, ultimo: { de_mi: true, tipo: 'conversation', texto: VIEJO, tiene_media: false, eliminado: false }, cust_id: 100, cliente: 'Electricidad Demo SRL', vendedor: null };
let mensajes;

beforeEach(() => {
  localStorage.clear();
  mensajes = [
    msj({ id: 10, ts: min(-40), texto: 'Hola, buen día. ¿Tienen la cámara domo en stock?' }),
    msj({ id: 11, ts: min(-36), de_mi: true, ack: 3, texto: '¡Hola, Martín! Sí, tenemos.', editable_hasta: min(-21) }),
    msj({ id: 12, ts: min(-4), texto: 'Genial. ¿Cuántas te quedan y a qué hora puedo pasar?' }),
    msj({ id: 13, ts: min(-2), de_mi: true, ack: 3, texto: VIEJO, editable_hasta: min(13) }),
  ];
  vi.spyOn(api, 'put').mockImplementation((url, body) =>
    Promise.resolve({ data: url === '/whatsapp/mensajes/13' ? { ...mensajes[3], texto: body.texto, editado: true } : null }),
  );
  vi.spyOn(api, 'get').mockImplementation((url) => {
    const data = {
      '/whatsapp/vinculacion': [],
      '/whatsapp/chats': { items: [CHAT], total: 1, conteos: { todos: 1, mios: 1, sin_responder: 0, por_vincular: 0, internos: 0 }, lineas: [{ phone_id: 2, linea: 'Línea de Carla' }], carpetas: [] },
      '/whatsapp/chats/1': { chat: CHAT, cliente: null, otros_chats: [], puede_responder: true },
      '/whatsapp/chats/1/mensajes': { items: mensajes, hay_mas: false },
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

  it('the pencil, the box and "Editado"', async () => {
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
    await page.getByRole('button', { name: /Electricidad Demo SRL/ }).first().click();
    const burbuja = () => document.querySelector('[data-mensaje="13"]');
    await expect.poll(burbuja).toBeTruthy();
    await userEvent.hover(burbuja());
    const lapiz = page.getByRole('button', { name: 'Editar este mensaje' });
    await expect.element(lapiz).toBeVisible();
    expect(lapiz.elements()).toHaveLength(1);
    await foto('01-lapiz');
    await lapiz.click();
    const caja = page.getByRole('textbox', { name: 'Editar mensaje' });
    await caja.fill(NUEVO);
    expect(document.querySelectorAll('footer textarea').length).toBe(2);
    await expect.element(page.getByPlaceholder('Escribí una respuesta o / para elegir una…')).not.toBeVisible();
    const { bottom, right } = page.getByRole('button', { name: 'Guardar cambios' }).element().getBoundingClientRect();
    expect(bottom).toBeLessThanOrEqual(alto);
    expect(right).toBeLessThanOrEqual(ancho);
    await foto('02-editar');
    await page.getByRole('button', { name: 'Guardar cambios' }).click();
    await expect.element(page.getByText('Editado')).toBeVisible();
    await expect.element(page.getByPlaceholder('Escribí una respuesta o / para elegir una…')).toBeVisible();
    await foto('03-editado');
  });
});
