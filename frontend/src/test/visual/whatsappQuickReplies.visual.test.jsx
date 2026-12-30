import { it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import WhatsappBandeja from '../../pages/WhatsappBandeja';
import Sidebar from '../../components/Sidebar';
import layout from '../../components/AppLayout.module.css';
import { useAuthStore } from '../../store/authStore';
import { useChatDrafts } from '../../store/whatsappDraftsStore';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    tienePermiso: (codigo) => codigo.startsWith('whatsapp.'),
    tieneAlgunPermiso: () => true,
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const DIR = import.meta.env.VITE_QUICK_SHOTS_DIR;
const LAYOUT = '/ml-publications/layouts/whatsapp';

const chat = (extra) => ({
  telefono: '5491100000142',
  nombre: 'Martín',
  phone_id: 1,
  linea: 'Ventas general',
  estado: 'vinculado',
  volvio_a_escribir: false,
  ultimo_mensaje: '2026-12-09T13:42:00Z',
  sin_responder_desde: null,
  ultimo: { de_mi: false, tipo: 'chat', texto: '¿Tienen la cámara domo en stock?', tiene_media: false, eliminado: false },
  cust_id: 100,
  cliente: 'Electricidad Demo SRL',
  vendedor: { sm_id: 30, nombre: 'Carla Demo', fuente: 'gbp' },
  ...extra,
});
const CHATS = [
  chat({ chat_id: 1 }),
  chat({ chat_id: 2, telefono: '5491100000718', nombre: 'Lucía', cliente: null, cust_id: null, estado: 'pendiente' }),
  chat({ chat_id: 3, telefono: '5491100000333', nombre: 'Taller Norte', cliente: 'Taller Norte SA', cust_id: 101 }),
];
const LISTA = {
  items: CHATS,
  total: 3,
  conteos: { todos: 3, mios: 1, sin_responder: 0, por_vincular: 1, internos: 0 },
  lineas: [{ phone_id: 1, linea: 'Ventas general' }],
};
const mensaje = (extra) => ({
  de_mi: false,
  tipo: 'chat',
  texto: null,
  ack: null,
  tiene_media: false,
  media_tipo: null,
  media_bytes: null,
  editado: false,
  eliminado: false,
  cita: null,
  ...extra,
});
const MENSAJES = [
  mensaje({ id: 10, ts: '2026-12-08T19:05:00Z', texto: '¿Tienen la cámara domo en stock?' }),
  mensaje({ id: 11, ts: '2026-12-09T13:40:00Z', de_mi: true, ack: 3, texto: 'Sí, hay stock', cita: { de_mi: false, texto: '¿Tienen la cámara domo en stock?' } }),
];

const reply = (id, shortcut, body, more) => ({ id, shortcut, body, mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [], variables: [], ...more });
const variable = (id, name, value, more) => ({ id, name, value, mine: true, for_me: true, can_edit: true, shared_by: null, user_ids: [], role_ids: [], ...more });
const theirs = { mine: false, can_edit: false, shared_by: 'Lorena Demo' };
const ALIAS = variable(3, 'alias', 'demo.alias.pago', theirs);
const VARIABLES = [
  variable(1, 'direccion', 'Av. Siempreviva 742, de lunes a viernes de 9 a 17'),
  variable(2, 'garantia', 'La garantía es de 12 meses con la factura.', { role_ids: [2] }),
  ALIAS,
];
const REPLIES = [
  reply(1, 'precio', 'Hola {nombre}, el precio es con IVA incluido y lo mantenemos por 48 horas. ¿Te lo reservo?'),
  reply(2, 'presupuesto', 'Hola {nombre}, te paso el presupuesto {número de presupuesto}. Cualquier duda escribime. Saludos, {mi_nombre}.', { role_ids: [2] }),
  reply(3, 'retiro', 'Podés retirar tu pedido en {direccion}. Traé el DNI y el número de pedido.', { variables: [VARIABLES[0]] }),
  reply(4, 'gracias', '¡Gracias por tu compra, {nombre}!'),
  reply(5, 'horario', 'Atendemos de lunes a viernes de 9 a 18.', theirs),
  reply(6, 'transferencia', 'Alias para transferir: {alias}. Cuando la hagas, mandame el comprobante por acá.', { ...theirs, variables: [ALIAS] }),
];
const ASKED = { id: 1, name: 'direccion', user_ids: [], role_ids: [2], to: ['rol Ventas'] };
const PEOPLE = { users: ['Carla Demo', 'Lorena Demo', 'Martín Demo'].map((name, i) => ({ id: i + 1, name })), roles: [{ id: 1, name: 'Administración' }, { id: 2, name: 'Ventas' }] };
let replies;
let values;
let broken;
beforeEach(() => {
  useChatDrafts.setState({ chats: {} }); // what is written stays with its chat, also between cases
  localStorage.clear();
  replies = REPLIES;
  values = { nombre: null, variables: {} };
  broken = null;
  useAuthStore.setState({ user: { id: 1, nombre: 'Carla Demo' } });
  vi.spyOn(api, 'put').mockImplementation((url, data) => Promise.resolve({ data }));
  vi.spyOn(api, 'post').mockResolvedValue({ data: {} });
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === broken) return Promise.reject(new Error('500'));
    if (url === LAYOUT) return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/whatsapp/chats') return Promise.resolve({ data: LISTA });
    if (url === '/whatsapp/chats/1') return Promise.resolve({ data: { chat: CHATS[0], cliente: null, otros_chats: [], puede_responder: true } });
    if (url === '/whatsapp/chats/1/mensajes') return Promise.resolve({ data: { items: MENSAJES, hay_mas: false } });
    if (url === '/whatsapp/quick-replies') return Promise.resolve({ data: replies });
    if (url === '/text-variables') return Promise.resolve({ data: { my_name: null, variables: replies.length ? VARIABLES : [] } });
    if (url === '/whatsapp/chats/1/text-values') return Promise.resolve({ data: values });
    if (url === '/text-variables/recipients') return Promise.resolve({ data: PEOPLE });
    return Promise.resolve({ data: {} });
  });
});

const box = () => page.getByRole('textbox', { name: 'Responder', exact: true });
const type = (text) => userEvent.fill(box(), text);
const press = (name) => userEvent.click(page.getByRole('button', { name, exact: true }).first());
const list = () => page.getByRole('listbox', { name: 'Respuestas rápidas' });
const seesList = () => expect.element(list()).toBeVisible();
const budget = async () => {
  await type('/presu');
  await seesList();
  await userEvent.keyboard('{Enter}');
  await expect.element(page.getByLabelText('Número de presupuesto')).toBeVisible();
};
const mine = async () => {
  await type('/');
  await press('Mis respuestas');
  await expect.element(page.getByRole('heading', { name: 'Compartidas' })).toBeVisible();
};
const tab = (name) => userEvent.click(page.getByRole('tab', { name }));
const PASTED = `/precio
Hola {nombre}, el precio es con IVA incluido.
/garantia
La garantía es de 12 meses.
Guardá la factura.
/envio
/horario\tAtendemos de lunes a viernes de 9 a 18.`;

const SCREENS = [
  ['01-barra-abre-la-lista', async () => { await type('/'); await seesList(); }],
  ['02-filtra-al-escribir', async () => {
    await type('/pre');
    await seesList();
    await userEvent.keyboard('{ArrowDown}');
    expect(document.querySelector('[role="option"][aria-selected="true"]').textContent).toContain('/presupuesto');
  }],
  ['03-ninguna-coincide', async () => { await type('/zzz'); await expect.element(page.getByText('Ninguna respuesta con «zzz»')).toBeVisible(); }],
  ['04-boton-con-texto-ya-escrito', async () => {
    await type('Buen día. ');
    await press('Respuestas rápidas');
    await seesList();
    expect(box().element().value).toBe('Buen día. ');
  }],
  ['05-queda-en-el-cuadro', async () => {
    await type('/precio');
    await seesList();
    await userEvent.keyboard('{Enter}');
    await vi.waitFor(() => expect(box().element().value).toMatch(/^Hola Martín, el precio/));
    expect(api.post).not.toHaveBeenCalled();
  }],
  ['06-un-dato-sin-completar', budget],
  ['07-enviar-con-un-dato-sin-completar', async () => {
    await budget();
    await press('Enviar');
    await expect.element(page.getByText('Falta completar {número de presupuesto}.')).toBeVisible();
    expect(api.post).not.toHaveBeenCalled();
  }],
  ['08-dato-completado', async () => {
    await budget();
    await userEvent.fill(page.getByLabelText('Número de presupuesto'), '1234');
    expect(box().element().value).toBe('Hola Martín, te paso el presupuesto 1234. Cualquier duda escribime. Saludos, Carla Demo.');
  }],
  ['09-mis-respuestas', mine],
  ['10-nueva-y-compartir', async () => {
    await type('/');
    await press('Nueva');
    await userEvent.click(page.getByText('Rol Ventas'));
    await userEvent.fill(page.getByLabelText('Atajo'), 'garantia');
    await userEvent.fill(page.getByLabelText('Mensaje', { exact: true }), 'Hola , la garantía es de 12 meses. Saludos, {mi_nombres}.');
    const text = page.getByLabelText('Mensaje', { exact: true }).element();
    text.setSelectionRange(5, 5);
    await press('Agregar {nombre}');
    await vi.waitFor(() => expect(text.selectionStart).toBe(13)); // after what was put in
    expect(text.value).toBe('Hola {nombre}, la garantía es de 12 meses. Saludos, {mi_nombres}.');
    await expect.element(page.getByText('{mi_nombres} no se completa solo. ¿Quisiste poner {mi_nombre}?')).toBeVisible();
    expect(page.getByRole('group', { name: 'Datos que se completan solos' }).element().textContent).toContain('Nombre del cliente→ Martín');
    page.getByLabelText('Atajo').element().scrollIntoView({ block: 'center' });
  }],
  ['11-editar', async () => { await mine(); await press('Editar presupuesto'); expect(document.body.textContent).not.toContain('¿Quisiste poner'); }],
  ['12-pegar-varias', async () => {
    await mine();
    await press('Pegar varias');
    await userEvent.fill(page.getByLabelText('Pegá tus respuestas'), PASTED);
    await expect.element(page.getByText('Guardar 2 respuestas')).toBeVisible();
    await expect.element(page.getByRole('button', { name: 'Agregar {nombre}' })).toBeVisible();
  }],
  ['13-la-primera-vez', async () => {
    await type('/');
    await expect.element(page.getByText('Todavía no tenés respuestas rápidas.')).toBeVisible();
  }],
  ['15-panel-con-todas', async () => {
    await budget();
    const panel = page.getByRole('group', { name: 'Datos del mensaje' });
    expect([...panel.element().querySelectorAll('textarea')].map((t) => t.value)).toEqual(['Martín', '', 'Carla Demo']);
    await userEvent.fill(panel.getByLabelText('Nombre', { exact: true }), 'Martina');
    await userEvent.fill(panel.getByLabelText('Número de presupuesto'), '1234');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/whatsapp/chats/1/text-values', { variable_id: null, value: 'Martina' }));
    expect(box().element().value).toBe('Hola Martina, te paso el presupuesto 1234. Cualquier duda escribime. Saludos, Carla Demo.');
    await expect.element(panel.getByText('Cambiado a mano')).toBeVisible();
  }],
  ['16-llave-abre-las-variables', async () => {
    await userEvent.click(box());
    await userEvent.keyboard('Buen día {{');
    await expect.element(page.getByRole('listbox', { name: 'Variables' })).toBeVisible();
  }],
  ['17-variable-sin-respuesta', async () => {
    await userEvent.click(box());
    await userEvent.keyboard('Buen día {{nom');
    await expect.element(page.getByRole('listbox', { name: 'Variables' })).toBeVisible();
    await userEvent.keyboard('{Enter}');
    await vi.waitFor(() => expect(box().element().value).toBe('Buen día Martín'));
    await userEvent.keyboard(', estamos en {{direccion}');
    await vi.waitFor(() => expect(box().element().value).toBe(`Buen día Martín, estamos en ${VARIABLES[0].value}`));
    expect(api.post).not.toHaveBeenCalled();
  }],
  ['18-variables', async () => { await mine(); await tab('Variables'); await expect.element(page.getByText('{direccion}', { exact: true })).toBeVisible(); }],
  ['19-nueva-variable', async () => {
    await mine();
    await tab('Variables');
    await press('Nueva variable');
    await userEvent.fill(page.getByLabelText('Nombre de la variable'), 'horario');
    await userEvent.fill(page.getByLabelText('Qué pone'), 'Lunes a viernes de 9 a 18');
  }],
  ['20-borrar-variable-en-uso', async () => {
    await mine();
    await tab('Variables');
    await press('Borrar {direccion}');
    await expect.element(page.getByText('Está en /retiro. Si la borrás, ahí te va a pedir el dato.')).toBeVisible();
  }],
  ['21-crear-variable-en-la-respuesta', async () => {
    await type('/');
    await press('Nueva');
    await userEvent.fill(page.getByLabelText('Atajo'), 'local');
    await userEvent.fill(page.getByLabelText('Mensaje', { exact: true }), 'Estamos en {direccion}. ');
    await userEvent.click(page.getByText('Rol Ventas'));
    await press('Crear una variable');
    await expect.element(page.getByText(/Al guardar te preguntamos si compartís lo que pone {direccion}/)).toBeInTheDocument();
    page.getByLabelText('Nombre de la variable').element().scrollIntoView({ block: 'center' });
  }],
  ['22-pregunta-al-duenio', async () => {
    await mine();
    await expect.element(page.getByRole('group', { name: '¿Compartir {direccion}?' })).toBeVisible();
  }],
  ['23-aviso-en-la-lista', async () => { await type('/'); await expect.element(page.getByText('1 dato tuyo por confirmar')).toBeVisible(); }],
  ['24-ya-contestada', async () => {
    await mine();
    page.getByText('Quienes la reciben ven lo que pone {direccion}.').element().scrollIntoView({ block: 'center' });
  }],
  ['25-variables-sin-leer', async () => {
    await type('Estamos en {direccion}');
    await press('Enviar');
    await expect.element(page.getByRole('button', { name: 'Enviar igual' })).toBeVisible();
    expect(api.post).not.toHaveBeenCalled();
  }],
  ['26-nombre-sin-leer', async () => {
    await type('/precio');
    await seesList();
    await userEvent.keyboard('{Enter}');
    await expect.element(page.getByText(/No se pudo leer si alguien corrigió {nombre} en este chat/)).toBeVisible();
  }],
  ['14-fecha-o-enlace-no-abre', async () => {
    await type('Te espero el 10/12, es https://ejemplo.com/');
    await new Promise((r) => setTimeout(r, 100));
    expect(document.querySelector('[role="listbox"]')).toBeNull();
  }],
];

for (const [name, act] of SCREENS) {
  for (const width of [...(name.startsWith('15') ? [1920] : []), 1440, 1366, 390]) {
    for (const theme of ['light', 'dark']) {
      it(`${name} ${width} ${theme}`, async () => {
        if (name.startsWith('13')) replies = [];
        if (/^2[234]/.test(name)) replies = REPLIES.map((r) => (r.id === 3 ? { ...r, role_ids: [2], own_variables: [{ ...ASKED, shared: name.startsWith('24') ? true : null }] } : r));
        if (name.startsWith('25')) broken = '/text-variables';
        if (name.startsWith('26')) broken = '/whatsapp/chats/1/text-values';
        await page.viewport(width, { 1920: 1080, 1440: 900, 1366: 768, 390: 844 }[width]);
        setTheme(theme);
        await render(
          <MemoryRouter initialEntries={['/whatsapp']}>
            <div className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
              {width > 390 && <Sidebar />}
              <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden={String(width === 390)}>
                <main className={layout.mainContent} style={{ marginTop: 0 }}><WhatsappBandeja /></main>
              </div>
            </div>
          </MemoryRouter>,
        );
        await userEvent.click(page.getByText('Electricidad Demo SRL').first());
        await expect.element(box()).toBeVisible();
        await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/whatsapp/quick-replies'));
        await act();
        expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
        if (DIR) await page.screenshot({ path: `${DIR}/${name}-${width}-${theme}.png` });
      });
    }
  }
}
