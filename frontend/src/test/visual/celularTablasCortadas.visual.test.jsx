/**
 * Precios por Lista, Tickets and its settings, Empleados, Perfiles de medidas and Últimos Cambios on a phone
 * (tablas-celular): the page never gets wider than the screen, every table slides to its last column with the name of
 * the row pinned, and what a tap opens can be read, used and closed. Real pages and CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularTablasCortadas.visual.test.jsx
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import PreciosListas from '../../pages/PreciosListas';
import UltimosCambios from '../../pages/UltimosCambios';
import AdministracionPerfilesMedidas from '../../pages/AdministracionPerfilesMedidas';
import Tickets from '../../pages/Tickets';
import TicketsAdmin from '../../pages/TicketsAdmin';
import Empleados from '../../pages/Empleados';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true, tieneAlgunPermiso: () => true }) }));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const LARGO = 'Router inventado de doble banda con antenas externas y soporte de pared';
const precio = { precio: 1234567.89, mla: 'MLA0000000001', cotizacion_dolar: 1450 };
const PRODUCTO = { item_id: 1, codigo: '7790000000010', descripcion: LARGO, marca: 'Marca Inventada', stock: 12, costo: 1000, precios_listas: { 4: precio, 17: precio, 14: precio, 13: precio, 23: precio } };
const CAMBIO = {
  id: 1, fecha_cambio: '2026-12-22T14:30:00Z', usuario_nombre: 'Persona Inventada', usuario_email: 'persona.inventada@example.com', codigo: '7790000000010', descripcion: LARGO, marca: 'Marca Inventada',
  tipo_accion: 'modificar_precio_clasica', valores_anteriores: { precio_clasica: 1000 }, valores_nuevos: { precio_clasica: 1200 }, comentario: 'Comentario inventado',
};
const PERFIL = { id: 1, name: 'Caja inventada de nombre largo 30x20x10', weight: '1200 g', width: '30 cm', height: '20 cm', depth: '10 cm', categorias_en_uso: 3 };
const SECTOR = { id: 1, nombre: 'Sector inventado de nombre largo', codigo: 'sector_inventado', color: '#3b82f6', activo: true };
const TIPO = { id: 1, nombre: 'Tipo de ticket inventado', codigo: 'tipo_inventado', color: '#22c55e', workflow_id: 1, schema_campos: {} };
const TICKET = {
  id: 1000, titulo: LARGO, resumen: 'Resumen inventado', descripcion: 'No se puede abrir la pantalla.\nPasa siempre.', prioridad: 'alta', sector: SECTOR, estado: { id: 1, nombre: 'En revisión', color: '#f59e0b', codigo: 'revision' },
  tipo_ticket: TIPO, creador: { id: 1, nombre: 'Persona Inventada' }, asignado_a: { id: 2, nombre: 'Otra Persona' }, created_at: '2026-12-22T14:30:00Z',
};
const ESTADOS = [1, 2].map((id) => ({ id, codigo: `estado_inventado_${id}`, nombre: `Estado inventado ${id}`, color: '#3b82f6', orden: id, es_inicial: id === 1, es_final: id === 2 }));
const WORKFLOW = {
  id: 1, nombre: 'Workflow inventado de nombre largo', descripcion: 'Descripción inventada', es_default: true, activo: true, estados: ESTADOS,
  transiciones: [{ id: 1, estado_origen_id: 1, estado_destino_id: 2, nombre: 'Pasar al siguiente estado', requiere_permiso: 'tickets.admin' }],
};
const EMPLEADO = { id: 1, legajo: '1042', nombre: 'Persona Inventada', apellido: 'Apellido Inventado Largo', dni: '30000000', puesto: 'Puesto inventado', area: 'Depósito', estado: 'activo', fecha_ingreso: '2020-01-01', usuario_id: 5, domicilio: 'Calle Inventada 123' };
const CONFIG = { id: 1, nombre: 'Nombre inventado', descripcion: LARGO, activo: true, requiere_vencimiento: true, requiere_documentacion: true };
const DUENO = { empleado_id: 9, legajo: '0012', nombre: 'Apellido Inventado, Persona' };
const varios = (fila) => Array.from({ length: 8 }, (_, i) => ({ ...fila, id: i + 1, ...(fila.item_id && { item_id: i + 1 }), ...(fila.titulo && { id: 1000 + i }) }));

const RESPUESTAS = [
  [/^\/productos\/precios-listas$/, { productos: varios(PRODUCTO), total: 1280 }],
  [/ultimos-cambios|auditoria/, varios(CAMBIO)],
  [/^\/tn-measurement-profiles$/, varios(PERFIL)],
  [/\/tickets\/tickets\/\d+$/, TICKET],
  [/\/tickets\/tickets$/, { items: varios(TICKET), total: 128 }],
  [/\/tickets\/.*(tablero|board)/, { columnas: ['Inbox', 'En revisión', 'Listo'].map((etiqueta, i) => ({ clave: `${i}`, etiqueta, color: '#3b82f6', total: 8, items: varios(TICKET) })) }],
  [/\/tipos-ticket$/, varios(TIPO)],
  [/\/workflows$/, [WORKFLOW]],
  [/\/tickets\/sectores$/, varios(SECTOR)],
  [/\/sectores\/\d+\/usuarios$/, [{ id: 1, usuario_id: 1, usuario: { id: 1, nombre: 'Persona Inventada', email: 'persona.inventada.larga@example.com' }, nombre: 'Persona Inventada' }]],
  [/^\/rrhh\/empleados\/contadores$/, { activos: 48, licencia: 2, bajas: 11 }],
  [/^\/rrhh\/empleados\/filtros\/opciones$/, { areas: ['Depósito'], puestos: ['Puesto inventado'] }],
  [/^\/rrhh\/empleados\/\d+\/documentos$/, [{ id: 1, nombre_archivo: 'documento-inventado-de-nombre-muy-largo-para-ver-si-entra.pdf', tipo_documento_nombre: 'DNI', descripcion: LARGO, fecha_vencimiento: '2027-01-01', tamano_bytes: 1000 }]],
  [/^\/rrhh\/empleados\/\d+\/horarios$/, [{ id: 1, horario_nombre: 'Turno inventado de la mañana', hora_entrada: '09:00', hora_salida: '18:00', prioridad: 1 }]],
  [/^\/rrhh\/empleados\/\d+\/unificacion$/, { empleado_id: 1, usuario_id: null, sm_id: 7, vendedor: 'VENDEDOR INVENTADO', whatsapp: [], internos: [{ cuenta_id: 501, nombre: 'Interno inventado (ext. 400)' }] }],
  [/^\/rrhh\/unificacion\/opciones$/, { vendedores: [{ sm_id: 7, nombre: 'VENDEDOR INVENTADO DE NOMBRE LARGO', legajo: DUENO }], whatsapp: [{ phone_id: 1, label: 'Línea inventada de ventas', session: 'sesion-inventada-larga', legajo: DUENO }], internos: [{ cuenta_id: 501, nombre: 'Interno inventado (ext. 400)' }] }],
  [/^\/rrhh\/empleados\/\d+$/, EMPLEADO],
  [/^\/rrhh\/empleados$/, { items: varios(EMPLEADO), total: 128 }],
  [/^\/rrhh\/(tipos-documento|motivos-baja)$/, varios(CONFIG)],
];

let escrituras;
let falla;
beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  escrituras = [];
  falla = null;
  // No request leaves the browser: whatever the page asks for, through any helper of services/api, is answered here.
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    if (config.method !== 'get') escrituras.push(`${config.method} ${ruta}`);
    if (falla?.test(ruta)) throw Object.assign(new Error('invented failure'), { config, response: { status: 404, data: {} } });
    return { data: RESPUESTAS.find(([patron]) => patron.test(ruta))?.[1] ?? [], status: 200, statusText: 'OK', headers: {}, config };
  };
});

async function pantalla(ancho, alto, theme, ui) {
  await page.viewport(ancho, alto);
  setTheme(theme);
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const quieto = () => Promise.all(document.getAnimations().filter((a) => a.effect.getComputedTiming().endTime !== Infinity).map((a) => a.finished.catch(() => {})));
const sinAnchoDeMas = () => expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);
/** On screen, whole, and with nothing over it. */
const seToca = (el) => {
  const r = el.getBoundingClientRect();
  expect(r.left).toBeGreaterThanOrEqual(0);
  expect(r.right).toBeLessThanOrEqual(window.innerWidth);
  expect(r.top).toBeGreaterThanOrEqual(0);
  expect(r.bottom).toBeLessThanOrEqual(window.innerHeight);
  expect(el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2))).toBe(true);
};
/** Slides the table to its end: its last column is whole and the one that names the row is still there. */
function llegaAlFinal(nombre) {
  const tabla = document.querySelector('table');
  const caja = tabla.parentElement;
  caja.scrollIntoView({ block: 'center' });
  caja.scrollLeft = caja.scrollWidth;
  const borde = caja.getBoundingClientRect();
  const titulos = [...tabla.querySelectorAll('thead th')];
  expect(titulos.at(-1).getBoundingClientRect().right).toBeLessThanOrEqual(borde.right + 1);
  const columna = titulos.findIndex((th) => th.textContent.trim() === nombre);
  const fija = titulos[columna].getBoundingClientRect();
  expect(fija.left).toBeGreaterThanOrEqual(borde.left - 1);
  expect(fija.right).toBeLessThan(borde.right);
  const fila = tabla.querySelector('tbody tr');
  expect(Math.abs(fila.children[columna].getBoundingClientRect().height - fila.getBoundingClientRect().height)).toBeLessThanOrEqual(2);
}
const filas = () => document.querySelectorAll('table tbody tr').length;
/** Nothing inside the box goes past its right edge, except what slides by itself. */
const nadaCortado = (caja) => {
  const borde = caja.getBoundingClientRect().right;
  const seDesliza = (e) => { for (let p = e.parentElement; p && p !== caja; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowX) && p.scrollWidth > p.clientWidth) return true; return false; };
  const fuera = [...caja.querySelectorAll('input, select, textarea, button, label, span, p')].filter((e) => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.right > borde + 1 && !seDesliza(e);
  });
  // A button shrunk under its own text.
  const apretados = [...caja.querySelectorAll('button')].filter((e) => e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1);
  expect(apretados.map((e) => e.textContent)).toEqual([]);
  expect(fuera.map((e) => `${e.tagName} ${e.textContent.slice(0, 30)}`)).toEqual([]);
};

describe.each([
  [360, 640, 'light'],
  [390, 844, 'light'],
  [390, 844, 'dark'],
])('phone %ix%i %s', (ancho, alto, theme) => {
  const abrir = (ui) => pantalla(ancho, alto, theme, ui);

  it.each([
    ['precios', PreciosListas, 'Código', 'Clásica'],
    ['cambios', UltimosCambios, 'Producto', 'Comentario'],
    ['perfiles', AdministracionPerfilesMedidas, 'Perfil', 'Borrar'],
    ['empleados', Empleados, 'Nombre', 'Desactivar'],
  ])('%s: the table slides to its end and a row opens whole', async (nombre, Pagina, columna, enLaFicha) => {
    const screen = await abrir(<Pagina />);
    await expect.poll(filas).toBe(8);
    sinAnchoDeMas();
    await shot(`${nombre}-${ancho}-${theme}`);
    llegaAlFinal(columna);
    sinAnchoDeMas();
    await shot(`${nombre}-final-${ancho}-${theme}`);
    document.querySelectorAll('td svg').forEach((icono) => expect(icono.getBoundingClientRect().width).toBeGreaterThanOrEqual(12));
    [...document.querySelector('table tbody tr').children].find((td) => !td.querySelector('button')).click();
    const ficha = screen.getByRole('dialog');
    await expect.element(ficha).toBeVisible();
    await quieto();
    expect(ficha.element().textContent).toMatch(new RegExp(enLaFicha, 'i'));
    // The actions are buttons of the sheet, never a line of its data.
    expect(ficha.element().querySelector('dl').textContent).not.toMatch(/Borrar/);
    await shot(`${nombre}-ficha-${ancho}-${theme}`);
    expect(escrituras).toEqual([]);
  });

  it('precios: the pages can be turned', async () => {
    const screen = await abrir(<PreciosListas />);
    await expect.poll(filas).toBe(8);
    for (const name of ['← Anterior', 'Siguiente →']) {
      const boton = screen.getByRole('button', { name }).element();
      boton.scrollIntoView({ block: 'center' });
      const r = boton.getBoundingClientRect();
      expect(r.left).toBeGreaterThanOrEqual(0);
      expect(r.right).toBeLessThanOrEqual(window.innerWidth);
    }
  });

  it('tickets: a tap on a row shows the ticket over the list, and it closes', async () => {
    const screen = await abrir(<Tickets />);
    await expect.poll(filas).toBe(8);
    sinAnchoDeMas();
    seToca(screen.getByRole('button', { name: 'Nuevo Ticket' }).element());
    await shot(`tickets-${ancho}-${theme}`);
    llegaAlFinal('Título');
    document.querySelector('table tbody tr td').click();
    await expect.element(screen.getByText('No se puede abrir la pantalla.')).toBeVisible();
    await quieto();
    const volver = screen.getByRole('button', { name: 'Volver a los tickets' });
    seToca(volver.element());
    seToca(screen.getByRole('heading', { name: LARGO }).element());
    // One way back, not two.
    expect(screen.getByRole('button', { name: 'Cerrar detalle' }).query()).toBeNull();
    const panel = volver.element().closest('[class*="detailPanel"]');
    await expect.poll(() => panel.querySelector('textarea')).not.toBeNull();
    // The last thing of the ticket is where a comment is written: inside the screen, and without the phone zooming in.
    const comentario = panel.querySelector('textarea');
    expect(comentario.getBoundingClientRect().right).toBeLessThanOrEqual(window.innerWidth);
    expect(parseFloat(getComputedStyle(comentario).fontSize)).toBeGreaterThanOrEqual(16);
    nadaCortado(panel);
    await shot(`tickets-detalle-${ancho}-${theme}`);
    panel.scrollTop = panel.scrollHeight;
    seToca(volver.element());
    await shot(`tickets-detalle-abajo-${ancho}-${theme}`);
    volver.element().click();
    await expect.element(screen.getByText('No se puede abrir la pantalla.')).not.toBeInTheDocument();
    expect(filas()).toBe(8);
  });

  it('tickets: a ticket that does not load can be closed', async () => {
    const screen = await abrir(<Tickets />);
    await expect.poll(filas).toBe(8);
    falla = /\/tickets\/tickets\/\d+$/;
    document.querySelector('table tbody tr td').click();
    const volver = screen.getByRole('button', { name: 'Volver a los tickets' });
    await expect.element(volver).toBeVisible();
    seToca(volver.element());
    volver.element().click();
    await expect.element(volver).not.toBeInTheDocument();
  });

  it.each(['Tablero por estado', 'Tablero por urgencia'])('tickets: %s keeps the page as wide as the screen', async (vista) => {
    const screen = await abrir(<Tickets />);
    const solapa = screen.getByRole('tab', { name: vista });
    solapa.element().scrollIntoView();
    seToca(solapa.element());
    solapa.element().click();
    await expect.element(screen.getByText('Inbox')).toBeVisible();
    // A card is as tall as its text.
    document.querySelectorAll('[class*="_card_"]').forEach((t) => expect(t.scrollHeight).toBeLessThanOrEqual(t.clientHeight + 1));
    document.querySelectorAll('[class*="_titulo_"]').forEach((t) => expect(t.clientHeight).toBeGreaterThanOrEqual(30));
    sinAnchoDeMas();
    seToca(screen.getByRole('button', { name: 'Nuevo Ticket' }).element());
    await shot(`tickets-${vista.split(' ').at(-1)}-${ancho}-${theme}`);
  });

  it('tickets: the new ticket window fits', async () => {
    const screen = await abrir(<Tickets />);
    screen.getByRole('button', { name: 'Nuevo Ticket' }).element().click();
    const campo = screen.getByRole('textbox', { name: /necesit/ }).or(screen.getByPlaceholder(/./).last());
    await expect.element(campo).toBeVisible();
    await quieto();
    expect(parseFloat(getComputedStyle(campo.element()).fontSize)).toBeGreaterThanOrEqual(16);
    sinAnchoDeMas();
    await shot(`tickets-nuevo-${ancho}-${theme}`);
  });

  it.each(['Sectores', 'Usuarios', 'Tipos de Ticket', 'Workflows'])('ticket settings: %s fits', async (solapa) => {
    const screen = await abrir(<TicketsAdmin />);
    const boton = screen.getByRole('button', { name: solapa, exact: true });
    boton.element().scrollIntoView();
    seToca(boton.element());
    boton.element().click();
    if (solapa !== 'Sectores') {
      await expect.poll(() => document.querySelectorAll('select option').length).toBeGreaterThan(1);
      await screen.getByRole('combobox').selectOptions('1');
    }
    if (solapa === 'Sectores' || solapa === 'Tipos de Ticket') {
      await expect.poll(filas).toBe(8);
      llegaAlFinal('Nombre');
    }
    if (solapa === 'Usuarios') await expect.element(screen.getByText('persona.inventada.larga@example.com')).toBeVisible();
    if (solapa === 'Workflows') await expect.element(screen.getByText('Workflow inventado de nombre largo')).toBeVisible();
    sinAnchoDeMas();
    nadaCortado(document.querySelector('[class*="_container_"]'));
    await shot(`config-${solapa.split(' ')[0]}-${ancho}-${theme}`);
    // Its form: every field inside its card.
    screen.getByRole('button', { name: /^(Crear Sector|Agregar Usuario|Nuevo Tipo|Crear Workflow)$/ }).element().click();
    const formulario = () => document.querySelector('[class*="_formCard_"], form');
    await expect.poll(formulario).not.toBeNull();
    nadaCortado(formulario());
    sinAnchoDeMas();
    await shot(`config-form-${solapa.split(' ')[0]}-${ancho}-${theme}`);
  });

  it('measures: the fields of the window do not make the phone zoom in', async () => {
    const screen = await abrir(<AdministracionPerfilesMedidas />);
    screen.getByRole('button', { name: 'Nuevo perfil' }).element().click();
    await expect.element(screen.getByText('Medidas de la caja')).toBeVisible();
    const campos = [...document.querySelectorAll('#perfil-medidas-form input')];
    expect(campos).toHaveLength(5);
    campos.forEach((campo) => expect(parseFloat(getComputedStyle(campo).fontSize)).toBeGreaterThanOrEqual(16));
    sinAnchoDeMas();
  });

  it.each(['Tipos de Documento', 'Motivos de Baja'])('employees: %s slides to its actions', async (solapa) => {
    const screen = await abrir(<Empleados />);
    const boton = screen.getByRole('button', { name: solapa });
    boton.element().scrollIntoView();
    seToca(boton.element());
    boton.element().click();
    await expect.poll(() => document.querySelector('thead th')?.textContent).toBe('Nombre');
    llegaAlFinal('Nombre');
    seToca(document.querySelector('table tbody tr button[title="Desactivar"]'));
    sinAnchoDeMas();
  });

  it('employees: every tab of the window can be reached and none cuts a field', async () => {
    const screen = await abrir(<Empleados />);
    await expect.poll(filas).toBe(8);
    document.querySelector('button[title="Editar"]').click();
    await expect.element(screen.getByRole('heading', { name: 'Editar Empleado' })).toBeVisible();
    const ventana = document.querySelector('.modal-tesla');
    for (const solapa of ['Datos', 'Dirección', 'Turnos', 'Documentos', 'Banco', 'Vínculos', 'Baja']) {
      const boton = [...ventana.querySelectorAll('[class*="modalTab_"]')].find((b) => b.textContent.startsWith(solapa) || b.textContent.trim() === solapa || b.textContent.includes(solapa));
      boton.scrollIntoView();
      seToca(boton);
      boton.click();
      await expect.poll(() => boton.className).toMatch(/modalTabActive/);
      if (solapa === 'Vínculos') await expect.element(screen.getByText('Vendedor del ERP')).toBeVisible();
      await quieto();
      nadaCortado(ventana);
      seToca(ventana.querySelector('.btn-close-tesla'));
      await shot(`empleado-${solapa}-${ancho}-${theme}`);
    }
    sinAnchoDeMas();
    expect(escrituras).toEqual([]);
  });
});
