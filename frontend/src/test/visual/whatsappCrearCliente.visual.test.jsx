/**
 * "Crear cliente" from a WhatsApp chat (owner 23/12) in real Chromium at 375 and 1366, both themes: the window with the
 * phone's customers and what the customer wrote, and the form preloaded, never wider than the screen. Invented data.
 * Screenshots (review aid, never a committed baseline):
 *
 *   VITE_WA_CREAR_CLIENTE_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/whatsappCrearCliente.visual.test.jsx
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import ClientePanel from '../../components/whatsappBandeja/ClientePanel';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => ['whatsapp.vincular', 'clientes.crear'].includes(codigo) }),
}));

const SHOTS_DIR = import.meta.env.VITE_WA_CREAR_CLIENTE_SHOTS_DIR;
const DETALLE = {
  chat: {
    chat_id: 1,
    telefono: '5491100000142',
    nombre: 'Martín Demo',
    linea: 'Ventas general',
    estado: 'pendiente',
    ultimo_mensaje: '2026-12-15T13:42:00Z',
    cust_id: null,
    cliente: null,
    vendedor: { sm_id: 9, nombre: 'Beto Demo', fuente: 'telefono' },
  },
  cliente: null,
  otros_chats: [],
};
const VENDEDORES = [
  { sm_id: 7, nombre: 'Carla Demo' },
  { sm_id: 9, nombre: 'Beto Demo' },
];
const RESPUESTAS = {
  '/whatsapp/chats/1/productos': { items: [] },
  '/whatsapp/chats/1/alta': {
    clientes: [{ cust_id: 310, nombre: 'Electricidad Demostración del Oeste SRL' }],
    documentos: [
      { tipo: 'CUIT', numero: '20123456786' },
      { tipo: 'DNI', numero: '30111222' },
    ],
    emails: ['administracion.compras@example.com'],
  },
  '/clientes/alta/opciones': {
    tipos_documento: ['DNI', 'CUIT', 'CUIL'],
    condiciones_fiscales: [{ fc_id: 2, fc_desc: 'Consumidor Final' }],
    provincias: [{ state_id: 1, state_desc: 'Buenos Aires' }],
    condicion_fiscal_dni: 2,
    habilitada: true,
    vendedores: VENDEDORES,
    vendedor: VENDEDORES[0],
    vendedor_editable: true,
  },
  '/clientes/alta/buscar': { documento: '20123456786', existentes: [], alta_pendiente: false },
  '/clientes/alta/padron': { documento: '20123456786', personas: [], motivo: 'ARCA no tiene datos para ese CUIT/CUIL. Cargalos a mano.' },
};

beforeEach(() => {
  vi.spyOn(api, 'get').mockImplementation((url) => Promise.resolve({ data: RESPUESTAS[url] ?? {} }));
});
afterAll(() => vi.restoreAllMocks());

const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};
const entra = (ancho) => {
  const ventana = document.querySelector('.modal-tesla');
  expect(ventana.getBoundingClientRect().right).toBeLessThanOrEqual(ancho);
  for (const el of ventana.querySelectorAll('button, input, select, li, p')) {
    expect(el.getBoundingClientRect().right).toBeLessThanOrEqual(ventana.getBoundingClientRect().right);
  }
};

describe.each([
  [375, 'light'],
  [375, 'dark'],
  [1366, 'light'],
  [1366, 'dark'],
])('WhatsApp "Crear cliente" at %i, %s theme', (ancho, theme) => {
  beforeEach(async () => {
    await page.viewport(ancho, 800);
    setTheme(theme);
  });

  it('offers what the chat has and preloads the form, inside the screen', async () => {
    const nada = () => {};
    render(
      <MemoryRouter>
        <ClientePanel detalle={DETALLE} abierto hoja={ancho < 768} onCerrar={nada} onCambio={nada} onElegir={nada} ahora={new Date('2026-12-15T15:00:00Z')} />
      </MemoryRouter>,
    );
    await shot(`01-panel-${ancho}-${theme}`);
    await page.getByRole('button', { name: 'Crear cliente' }).click();
    await expect.element(page.getByText(/ya es de un cliente/)).toBeVisible();
    entra(ancho);
    await shot(`02-documento-${ancho}-${theme}`);

    await page.getByRole('button', { name: 'Usar CUIT 20123456786' }).click();
    await page.getByRole('button', { name: 'Buscar', exact: true }).click();
    await expect.element(page.getByLabelText('Nombre', { exact: true })).toHaveValue('Martín Demo');
    await expect.element(page.getByLabelText('Vendedor')).toHaveValue('9');
    entra(ancho);
    await shot(`03-formulario-${ancho}-${theme}`);
  });

  it('shows who is creating it and its state, inside the panel', async () => {
    const nada = () => {};
    const alta_pendiente = { documento_tipo: 'CUIT', documento: '20123456786', estado: 'por_confirmar', creado_por: 'Carla Demo', creado_el: '2026-12-15T14:40:00Z' };
    render(
      <MemoryRouter>
        <ClientePanel detalle={{ ...DETALLE, alta_pendiente }} abierto hoja={ancho < 768} onCerrar={nada} onCambio={nada} onElegir={nada} ahora={new Date('2026-12-15T15:00:00Z')} />
      </MemoryRouter>,
    );
    const revisar = page.getByRole('button', { name: 'Revisar en GBP' });
    await expect.element(revisar).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(ancho);
    await shot(`04-pendiente-${ancho}-${theme}`);
  });
});
