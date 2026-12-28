/**
 * Sharing a contact (owner 28/12) in real Chromium, at 1440 and 390, light and dark: the clip's menu, choosing, and the
 * cards sent and received. Demo data only.
 *
 *   VITE_WHATSAPP_CONTACTOS_SHOTS_DIR=<dir> ... whatsappContactos   (also saves screenshots)
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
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

const DIR = import.meta.env.VITE_WHATSAPP_CONTACTOS_SHOTS_DIR;
const DIEGO = { nombre: 'Diego Técnico', telefono: '5491100000355' };
const AGENDA = [
  { nombre: 'Depósito Demo', telefono: '5491100000211' },
  DIEGO,
  { nombre: 'Distribuidora Ejemplo', telefono: '5491100000468' },
  { nombre: 'Daniela Demo', telefono: '5491100000590' },
];
const min = (n) => new Date(Date.now() + n * 60000).toISOString();
const msj = (e) => ({ de_mi: false, tipo: 'conversation', texto: null, ack: null, tiene_media: false, media_tipo: null, media_bytes: null, editado: false, eliminado: false, cita: null, editable_hasta: null, ...e });
const CHAT = { chat_id: 1, telefono: '5491100000142', nombre: 'Martín', phone_id: 2, linea: 'Línea de Carla', estado: 'vinculado', volvio_a_escribir: false, ultimo_mensaje: min(-2), sin_responder_desde: null, ultimo: { de_mi: false, tipo: 'contactMessage', texto: null, tiene_media: false, eliminado: false }, cust_id: 100, cliente: 'Electricidad Demo SRL', vendedor: null };
let mensajes;

beforeEach(() => {
  localStorage.clear();
  mensajes = [
    msj({ id: 10, ts: min(-40), texto: 'Hola, buen día. ¿Tienen la cámara domo en stock?' }),
    msj({ id: 11, ts: min(-36), de_mi: true, ack: 3, texto: 'Te paso el contacto del técnico.' }),
    msj({ id: 12, ts: min(-4), tipo: 'contactMessage', contactos: [{ nombre: 'Compras Electricidad Demo', telefonos: ['5491100000677'] }] }),
  ];
  vi.spyOn(api, 'post').mockImplementation((url) =>
    Promise.resolve({
      status: 201,
      data:
        url === '/whatsapp/chats/1/contactos'
          ? msj({ id: 13, ts: min(0), de_mi: true, ack: 1, tipo: 'contactsArrayMessage', contactos: AGENDA.slice(0, 2).map((c) => ({ nombre: c.nombre, telefonos: [c.telefono] })) })
          : {},
    }),
  );
  vi.spyOn(api, 'get').mockImplementation((url) => {
    const data = {
      '/whatsapp/vinculacion': [],
      '/whatsapp/chats': { items: [CHAT], total: 1, conteos: { todos: 1, mios: 1, sin_responder: 0, por_vincular: 0, internos: 0 }, lineas: [{ phone_id: 2, linea: 'Línea de Carla' }], carpetas: [] },
      '/whatsapp/chats/1': { chat: CHAT, cliente: null, otros_chats: [], puede_responder: true },
      '/whatsapp/chats/1/mensajes': { items: mensajes, hay_mas: false },
      '/whatsapp/chats/1/contactos': { linea: 'Línea de Carla', items: AGENDA },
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

  it('the menu, choosing and the cards', async () => {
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
    await expect.element(page.getByRole('group', { name: 'Contacto Compras Electricidad Demo' })).toBeVisible();
    await page.getByRole('button', { name: 'Adjuntar', exact: true }).click();
    const menu = page.getByRole('menu', { name: 'Adjuntar' });
    await expect.element(menu).toBeVisible();
    const caja = menu.element().getBoundingClientRect();
    expect(caja.left).toBeGreaterThanOrEqual(0);
    expect(caja.top).toBeGreaterThanOrEqual(0);
    expect(caja.right).toBeLessThanOrEqual(ancho);
    // whole and on top: what is painted at its last item is the item itself
    const contacto = page.getByRole('menuitem', { name: 'Contacto' });
    const r = contacto.element().getBoundingClientRect();
    expect(contacto.element().contains(document.elementFromPoint(r.left + 20, r.top + r.height / 2))).toBe(true);
    await foto('01-menu');
    await contacto.click();
    await page.getByRole('searchbox', { name: 'Buscar contacto' }).fill('d');
    await page.getByRole('checkbox', { name: /Depósito Demo/ }).click();
    await page.getByRole('checkbox', { name: /Diego Técnico/ }).click();
    const enviar = page.getByRole('button', { name: 'Enviar 2 contactos' });
    expect(enviar.element().getBoundingClientRect().bottom).toBeLessThanOrEqual(alto);
    await foto('02-elegir');
    await enviar.click();
    await expect.element(page.getByRole('group', { name: 'Contacto Diego Técnico' })).toBeVisible();
    await foto('03-tarjetas');
  });
});
