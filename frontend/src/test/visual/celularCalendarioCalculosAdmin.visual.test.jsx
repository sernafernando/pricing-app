/**
 * Calendario, Cálculos and Admin on a phone (tablas-celular): the calendar opens on the day, a week and a month slide
 * with readable columns, a calculation is edited in a window with every field in sight, and every Admin tab fits the
 * screen with its tables sliding under a pinned name. Real pages and CSS, real Chromium, invented data.
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularCalendarioCalculosAdmin.visual.test.jsx
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { llegaAlFinal, nadaCortado, quieto, seToca, sinAnchoDeMas } from './celularHelpers';
import api from '../../services/api';
import Admin from '../../pages/Admin';
import Calculos from '../../pages/Calculos';
import OdooCalendario from '../../pages/OdooCalendario';
import calendario from '../../components/odooCalendario/Calendario.module.css';

const tienePermiso = () => true;
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ permisos: [], tienePermiso, tieneAlgunPermiso: tienePermiso, cargandoPermisos: false }) }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

// Thursday 10/12/2026, late in its week: the day a sliding week has to bring into sight by itself.
const DIA = '2026-12-10';
const EMPRESA = 'Computación Integral Inventada de San Martín SA';
const evento = (id, nombre, desde, hasta, extra) => ({ id, nombre, inicio: `${DIA}T${desde}:00-03:00`, fin: `${DIA}T${hasta}:00-03:00`, todo_el_dia: false, organizador: { usuario_id: 5, nombre: 'Persona Inventada' }, invitados: [], ubicacion: null, descripcion: null, privado: false, recurrente: false, cust_id: null, ref: null, invitados_editan: false, puede_editar: true, puede_borrar: true, ...extra });
const EVENTOS = [evento(1, 'Reunión inventada de compras', '09:00', '10:30'), evento(2, 'Visita inventada', '10:00', '11:00'), evento(3, 'Inventario inventado', '00:00', '00:00', { todo_el_dia: true, inicio: DIA, fin: DIA })];
const CUOTAS = [3, 6, 9, 12].map((cuotas) => ({ cuotas, pricelist_id: cuotas, precio: 1284500.55, comision_base_pct: 15.5, comision_total: 199097.59, limpio: 862000.1, markup_real: 12.35 }));
const CALCULO = { id: 1, descripcion: 'Router inventado de doble banda con antenas externas', ean: '7790000000010', cantidad: 12, costo: 612.5, moneda_costo: 'USD', tipo_cambio_usado: 1425, iva: 21, comision_ml: 12.5, costo_envio: 8500, precio_final: 1284500.55, markup_porcentaje: 12.35, limpio: 862000.1, fecha_creacion: '2026-12-09T13:42:00', precios_cuotas: { adicional_markup: 4, cuotas: CUOTAS } };
const GRUPOS = [1, 2, 14].map((id) => ({ id, nombre: id === 14 ? EMPRESA : `Grupo inventado ${id}`, activo: true, descripcion: null, cantidad_subcategorias: 3 }));
const COMISIONES = { id: 2, nombre: 'Versión inventada de diciembre', descripcion: 'Descripción inventada de la versión', activo: true, fecha_desde: '2026-12-01', fecha_hasta: null, comisiones_base: [1, 2].map((grupo_id) => ({ grupo_id, comision_base: 12.5 })), adicionales_cuota: [3, 6, 9, 12].map((cuotas) => ({ cuotas, adicional: 1 })) };
const CONSTANTES = { id: 1, fecha_desde: '2026-12-01', fecha_hasta: null, monto_tier1: 15000, comision_tier1: 1115, monto_tier2: 24000, comision_tier2: 2300, monto_tier3: 33000, comision_tier3: 2810, varios_porcentaje: 6.5, costo_d_porcentaje: 6.5, grupo_comision_default: 1, markup_adicional_cuotas: 4, offset_flex: 1284500.55, comision_tienda_nube: 1, comision_tienda_nube_tarjeta: 3 };
const DOMINIO = { id: 3, dominio: 'empresa-inventada.example.com', imap_host: 'imap.empresa-inventada.example.com', imap_puerto: 993, smtp_host: 'smtp.empresa-inventada.example.com', smtp_puerto: 587, usuario_es_direccion: true, buzones: 2 };
const BUZON = { id: 7, direccion: 'ventas@empresa-inventada.example.com', nombre: 'Ventas', imap_host: 'imap.example.com', imap_puerto: 993, smtp_host: 'smtp.example.com', smtp_puerto: 465, usuario: 'ventas@example.com', carpeta_enviados: null, activo: true, ultimo_error: 'Error inventado de la conexión', tiene_password: true, usuario_ids: [1, 2], rol_ids: [5] };
const BORRADO = { id: 7, item_id: 123, codigo: '7790000000010', descripcion: CALCULO.descripcion, deleted_at: '2026-12-01T10:00:00Z', source: 'auto', action: 'average_markup', reasons: ['no_stock', 'paused'], previous_price: 1284500.55, previous_markup: 25, kept_markup: 12.5, kept_markup_source: 'average', average_sales_count: 8, deleted_by_name: null, restored_at: null, restored_by_name: null, can_restore: true };

const RESPUESTAS = [
  [/^\/odoo\/calendario\/personas$/, [{ usuario_id: 5, odoo_uid: 5, nombre: 'Persona Inventada' }]],
  [/^\/odoo\/calendario\/eventos$/, EVENTOS],
  [/^\/odoo\/calendario\/cumpleanos$/, []],
  [/^\/calculos$/, [CALCULO, { ...CALCULO, id: 2, precios_cuotas: null }]],
  [/^\/comisiones\/calculadas$/, [1, 2].map((grupo_id) => ({ grupo_id, lista_4: 12.5 * grupo_id, lista_3_cuotas: 19.5, lista_6_cuotas: 24.5, lista_9_cuotas: 29.5, lista_12_cuotas: 34.5 }))],
  [/^\/comisiones\/vigente$/, COMISIONES],
  [/^\/comisiones\/versiones$/, [COMISIONES]],
  [/^\/admin\/grupos-comision$/, GRUPOS],
  [/^\/admin\/subcategorias-grupos$/, [{ subcat_id: 3821, nombre_subcategoria: 'Subcategoría inventada de routers', nombre_categoria: 'Categoría inventada', grupo_id: 14, oculta: false }]],
  [/^\/admin\/subcategorias-categorias$/, { categorias: ['Categoría inventada'] }],
  [/^\/pricing-constants\/actual$/, CONSTANTES],
  [/^\/pricing-constants$/, [CONSTANTES, { ...CONSTANTES, id: 2, fecha_desde: '2026-11-01', fecha_hasta: '2026-12-01' }]],
  [/^\/mail\/dominios$/, [DOMINIO]],
  [/^\/mail\/buzones$/, [BUZON]],
  [/^\/mail\/firmas$/, { usuarios: [{ usuario_id: 5, nombre: 'Persona Inventada', email: 'persona@empresa-inventada.example.com', firma: null }], buzones: [{ buzon_id: 7, direccion: BUZON.direccion, nombre: 'Ventas', general: true, firma: null }] }],
  [/^\/usuarios$/, [1, 2].map((id) => ({ id, nombre: `Persona Inventada ${id}`, activo: true }))],
  [/^\/roles$/, [{ id: 5, nombre: 'Ventas' }]],
  [/^\/gbp\/ws-vendedores$/, [{ id: 3, sm_id: 7, sm_nombre: 'Vendedora Inventada', usuario: 'ws.vendedora.inventada', activo: true, tiene_password: true, probado_el: '2026-12-09T13:42:00Z', ultimo_error: 'Error inventado de GBP' }]],
  [/empresas/, [{ id: 1, nombre: 'Empresa inventada', razon_social: EMPRESA, cuit: '30-00000000-0', direccion: 'Calle Inventada 1234', activo: true }]],
  [/^\/tiendas-oficiales$/, [{ store_id: 57997, nombre: 'Tienda inventada', clave: 'inventada', orden: 0, activa: true }]],
  [/^\/marcas-visibles$/, { excepciones: [{ id: 7, marca: 'Marca inventada', creado_por: 'Persona Inventada', created_at: '2026-12-09T12:00:00Z', con_stock: false }], marcas: [] }],
  [/settings$/, { stock_days: 30, paused_days: 45, unchanged_days: 60, action: 'delete', safety_markup: 10, updated_at: null, updated_by_name: null }],
  [/deletions$/, { items: [BORRADO], total: 1, page: 1, page_size: 50 }],
  [/^\/tipo-cambio\/actual$/, { compra: 1405, venta: 1425, fecha: '2026-12-10' }],
];

/** Whatever the page writes: a swipe must leave it empty. */
let escrituras;
beforeEach(() => {
  escrituras = [];
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    if (config.method !== 'get') escrituras.push({ metodo: config.method, ruta, datos: config.data && JSON.parse(config.data) });
    const data = RESPUESTAS.find(([patron]) => patron.test(ruta))?.[1] ?? [];
    return { data: structuredClone(data), status: 200, statusText: 'OK', headers: {}, config };
  };
  vi.spyOn(window, 'alert').mockImplementation(() => {});
});
afterEach(() => vi.restoreAllMocks());

const conDatos = (raiz = document) => [...raiz.querySelectorAll('table')].filter((t) => !t.closest('td') && t.querySelector('tbody tr > td:not([colspan])'));

const abrirEn = async (ancho, alto, theme, ui, ruta = '/') => {
  await page.viewport(ancho, alto);
  setTheme(theme);
  document.body.style.background = 'var(--cf-bg-app)';
  return render(<MemoryRouter initialEntries={[ruta]}>{ui}</MemoryRouter>);
};

describe.each([
  [360, 640, 'dark'],
  [390, 844, 'light'],
])('phone %ix%i %s', (ancho, alto, theme) => {
  const abrir = (ui, ruta) => abrirEn(ancho, alto, theme, ui, ruta);
  const foto = (nombre) => shot(`${nombre}-${ancho}`);
  /** Every table: nothing of a cell runs over the next one, and its last column is reached with the row's name there. */
  const revisarTablas = async (nombre, columnas, raiz) => {
    await expect.poll(() => conDatos(raiz).length).toBe(columnas.length);
    await quieto();
    sinAnchoDeMas();
    await foto(nombre);
    for (const [i, columna] of columnas.entries()) {
      const tabla = conDatos(raiz)[i];
      tabla.querySelectorAll('tbody tr:first-of-type > td:not([colspan])').forEach((td) => expect(td.scrollWidth, td.textContent).toBeLessThanOrEqual(td.clientWidth + 1));
      llegaAlFinal(columna, tabla);
      sinAnchoDeMas();
    }
    await foto(`${nombre}-final`);
  };
  const columnaDe = (nombre) => [...document.querySelectorAll('[role="group"]')].find((e) => e.getAttribute('aria-label') === nombre);
  const enPantalla = (el) => {
    const r = el.getBoundingClientRect();
    expect(r.left).toBeGreaterThanOrEqual(0);
    expect(r.right).toBeLessThanOrEqual(ancho + 0.5);
  };

  it('Calendario opens on the day, and a link to a week still opens the week', async () => {
    const screen = await abrir(<OdooCalendario />, `/?fecha=${DIA}`);
    await expect.element(screen.getByRole('button', { name: 'Día', exact: true })).toHaveAttribute('aria-pressed', 'true');
    const bloque = screen.getByRole('button', { name: /Reunión inventada/ });
    await expect.element(bloque).toBeVisible();
    await quieto();
    sinAnchoDeMas();
    await foto('calendario-dia');
    // Two events at once still leave each its name.
    expect(bloque.element().getBoundingClientRect().width).toBeGreaterThan(120);
    for (const nombre of ['Hoy', 'Anterior', 'Siguiente', 'Mes', 'Semana', 'Día', 'Nuevo evento', 'Pegar o arrastrar invitación']) {
      const boton = screen.getByRole('button', { name: nombre, exact: true }).element();
      seToca(boton);
      expect(boton.getBoundingClientRect().height, nombre).toBeGreaterThanOrEqual(39.5);
    }
  });

  it('Calendario, turning the phone sideways keeps the day', async () => {
    const screen = await abrir(<OdooCalendario />, `/?fecha=${DIA}`);
    const dia = screen.getByRole('button', { name: 'Día', exact: true });
    await expect.element(dia).toHaveAttribute('aria-pressed', 'true');
    await page.viewport(Math.max(alto, 800), ancho);
    await expect.poll(() => window.matchMedia('(max-width: 768px)').matches).toBe(false);
    await quieto();
    await expect.element(dia).toHaveAttribute('aria-pressed', 'true');
  });

  it('Calendario, a week slides with readable days, the hours in sight and the asked day on screen', async () => {
    const screen = await abrir(<OdooCalendario />, `/?vista=semana&fecha=${DIA}`);
    await expect.element(screen.getByRole('button', { name: 'Semana', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect.element(screen.getByRole('button', { name: /Reunión inventada/ })).toBeVisible();
    await quieto();
    sinAnchoDeMas();
    await foto('calendario-semana');
    const jueves = columnaDe('Jueves 10 de diciembre');
    expect(jueves.getBoundingClientRect().width).toBeGreaterThanOrEqual(96);
    enPantalla(jueves);
    // Opened at 08:00, under the day names, which stay over their column.
    const nueve = [...document.querySelectorAll(`.${calendario.hora}`)].find((e) => e.textContent.startsWith('09'));
    seToca(nueve);
    const titulo = [...document.querySelectorAll(`.${calendario.cabeceraDia}`)].find((e) => e.textContent.trim() === 'Jue 10');
    expect(Math.abs(titulo.getBoundingClientRect().left - jueves.getBoundingClientRect().left)).toBeLessThanOrEqual(1);
    seToca(titulo);
    const caja = document.querySelector(`.${calendario.marco}`);
    caja.scrollLeft = caja.scrollWidth;
    enPantalla(columnaDe('Domingo 13 de diciembre'));
    seToca(nueve);
    sinAnchoDeMas();
    await foto('calendario-semana-final');
    expect(escrituras).toEqual([]);
  });

  it('Calendario, a month slides with readable days', async () => {
    const screen = await abrir(<OdooCalendario />, `/?vista=mes&fecha=${DIA}`);
    await expect.element(screen.getByRole('button', { name: /Reunión inventada/ })).toBeVisible();
    await quieto();
    sinAnchoDeMas();
    await foto('calendario-mes');
    const jueves = columnaDe('Jueves 10 de diciembre');
    expect(jueves.getBoundingClientRect().width).toBeGreaterThanOrEqual(96);
    enPantalla(jueves);
    // The day names, over their column.
    const nombre = [...document.querySelectorAll(`.${calendario.cabeceraDia}`)][3];
    seToca(nombre);
    expect(Math.abs(nombre.getBoundingClientRect().left - jueves.getBoundingClientRect().left)).toBeLessThanOrEqual(1);
  });

  it('Calendario, "Hoy" brings today back after sliding the month away', async () => {
    const screen = await abrir(<OdooCalendario />, '/?vista=mes');
    const hoy = () => document.querySelector(`.${calendario.mes} .${calendario.esHoy}`);
    await expect.poll(hoy).toBeTruthy();
    await quieto();
    const marco = () => document.querySelector(`.${calendario.deslizaDias}`);
    const deHoy = marco().scrollLeft;
    marco().scrollLeft = deHoy > 100 ? 0 : 9999;
    await quieto();
    await screen.getByRole('button', { name: 'Hoy', exact: true }).click();
    await expect.poll(() => Math.abs(marco().scrollLeft - deHoy)).toBeLessThanOrEqual(1);
  });

  it('Calendario, the team list opens inside the screen', async () => {
    const screen = await abrir(<OdooCalendario />, `/?fecha=${DIA}`);
    await screen.getByRole('button', { name: 'Equipo' }).click();
    const buscar = screen.getByPlaceholder('Buscar persona...');
    await expect.element(buscar).toBeVisible();
    await quieto();
    await foto('calendario-equipo');
    sinAnchoDeMas();
    seToca(buscar.element());
    seToca(screen.getByRole('checkbox', { name: 'Persona Inventada' }).element());
  });

  it('Calendario, a new event fits the screen', async () => {
    const screen = await abrir(<OdooCalendario />, `/?fecha=${DIA}`);
    await screen.getByRole('button', { name: 'Nuevo evento' }).click();
    const ventana = document.querySelector('.modal-tesla');
    await quieto();
    nadaCortado(ventana);
    await foto('calendario-nuevo');
    await screen.getByLabelText('Nombre', { exact: true }).fill('Evento inventado');
    seToca(screen.getByRole('button', { name: 'Guardar', exact: true }).element());
  });

  it('Cálculos, the table, a row whole and its instalments', async () => {
    const screen = await abrir(<Calculos />);
    await revisarTablas('calculos', ['Descripción']);
    for (const nombre of [/Exportar Excel/, /Eliminar$/]) {
      const boton = screen.getByRole('button', { name: nombre }).first().element();
      boton.scrollIntoView({ block: 'center' });
      seToca(boton);
    }
    const fila = conDatos()[0].querySelector('tbody tr');
    fila.children[5].click();
    const ficha = screen.getByRole('dialog');
    await expect.element(ficha).toBeVisible();
    await quieto();
    nadaCortado(ficha.element());
    await foto('calculos-ficha');
    for (const dato of [CALCULO.ean, 'Precio Final', 'Markup', 'Limpio']) await expect.element(ficha.getByText(dato, { exact: true })).toBeInTheDocument();
    await expect.element(ficha.getByRole('button', { name: 'Eliminar' })).toBeInTheDocument();
    // The instalments open under the row and are read without sliding.
    await ficha.getByRole('button', { name: 'Ver cuotas' }).click();
    await expect.element(screen.getByText('12 Cuotas')).toBeInTheDocument();
    const caja = conDatos()[0].parentElement;
    for (const lado of [0, caja.scrollWidth]) {
      caja.scrollLeft = lado;
      document.querySelectorAll('.cuota-card-expandido').forEach(enPantalla);
    }
    await foto('calculos-cuotas');
    expect(escrituras).toEqual([]);
  });

  it('Cálculos, editing opens a window with every field, and only Guardar writes', async () => {
    const screen = await abrir(<Calculos />);
    await screen.getByRole('button', { name: 'Editar' }).first().click();
    await expect.poll(() => document.querySelector('.modal-tesla')).not.toBe(null);
    const ventana = page.elementLocator(document.querySelector('.modal-tesla'));
    await expect.element(ventana).toBeVisible();
    await quieto();
    nadaCortado(ventana.element());
    await foto('calculos-editar');
    for (const campo of ['Descripción', 'EAN', 'Cantidad', 'Costo', 'Moneda', 'TC Usado', 'IVA', 'Comisión ML', 'Envío', 'Precio Final']) await expect.element(ventana.getByLabelText(campo, { exact: true })).toBeInTheDocument();
    await expect.element(ventana.getByText('12 Cuotas')).toBeInTheDocument();
    await ventana.getByLabelText('Precio Final').fill('1300000');
    await ventana.getByRole('button', { name: 'Cancelar' }).click();
    await expect.poll(() => document.querySelector('.modal-tesla')).toBe(null);
    expect(escrituras).toEqual([]);
    await screen.getByRole('button', { name: 'Editar' }).first().click();
    const otra = page.elementLocator(document.querySelector('.modal-tesla'));
    await expect.element(otra.getByLabelText('Precio Final')).toHaveValue(CALCULO.precio_final);
    await otra.getByLabelText('Precio Final').fill('1300000');
    const guardar = otra.getByRole('button', { name: 'Guardar' });
    seToca(guardar.element());
    await guardar.click();
    await expect.poll(() => escrituras.length).toBe(1);
    expect(escrituras[0]).toMatchObject({ metodo: 'put', ruta: '/calculos/1', datos: { precio_final: '1300000', descripcion: CALCULO.descripcion } });
  });

  it('Admin, Comisiones and its new version', async () => {
    const screen = await abrir(<Admin />);
    await screen.getByRole('button', { name: 'Comisiones', exact: true }).click();
    await revisarTablas('admin-comisiones', ['Grupo']);
    const completar = screen.getByRole('button', { name: 'Completar versiones anteriores' }).element();
    completar.scrollIntoView({ block: 'center' });
    seToca(completar);
    const nueva = screen.getByRole('button', { name: /Nueva Versión/ });
    nueva.element().scrollIntoView({ block: 'center' });
    seToca(nueva.element());
    await nueva.click();
    const ventana = document.querySelector('.modal-comisiones');
    await quieto();
    nadaCortado(ventana);
    seToca(screen.getByRole('button', { name: 'Cerrar' }).element());
    seToca(screen.getByRole('button', { name: /Guardar Nueva Versión/ }).element());
    await revisarTablas('admin-nueva-version', ['Grupo'], ventana);
    await screen.getByRole('button', { name: 'Cancelar' }).click();
    screen.getByText(COMISIONES.nombre, { exact: true }).element().click();
    await expect.poll(() => document.querySelector('.modal-comisiones')).not.toBe(null);
    await quieto();
    nadaCortado(document.querySelector('.modal-comisiones'));
    document.querySelector('.modal-comisiones').querySelectorAll('.modal-footer button, .close-btn').forEach(seToca);
    await foto('admin-version-guardada');
    expect(escrituras).toEqual([]);
  });

  it('Admin, Constantes Pricing and its form', async () => {
    const screen = await abrir(<Admin />);
    await screen.getByRole('button', { name: 'Constantes Pricing' }).click();
    // Four columns fit without a pinned one: the label and its three tiers are read whole.
    await expect.poll(() => conDatos().length).toBe(2);
    await quieto();
    sinAnchoDeMas();
    await foto('admin-constantes');
    document.querySelectorAll('.constante-item').forEach((e) => expect(e.scrollWidth).toBeLessThanOrEqual(e.clientWidth));
    llegaAlFinal('', conDatos()[0]);
    await screen.getByRole('button', { name: /Editar Valores Actuales/ }).click();
    await quieto();
    nadaCortado(document.querySelector('.modal-content'));
    await foto('admin-constantes-editar');
    const guardar = screen.getByRole('button', { name: 'Guardar', exact: true }).element();
    guardar.scrollIntoView({ block: 'end' });
    seToca(guardar);
  });

  it.each([
    ['Empresas', ['Nombre']],
    ['Subcategorías', ['Subcategoría']],
    ['Borrado Clásica', ['Descripción']],
    ['Tiendas Oficiales', ['Nombre']],
    ['Marcas sin stock', ['Marca']],
    ['Mail', ['Dominio', 'Dirección', 'Persona', 'Casilla']],
    ['Usuarios GBP', ['Vendedor']],
  ])('Admin, %s', async (solapa, columnas) => {
    const screen = await abrir(<Admin />);
    await screen.getByRole('button', { name: solapa, exact: true }).click();
    await revisarTablas(`admin-${solapa}`, columnas);
    expect(escrituras).toEqual([]);
  });

  it('Admin, the side windows of Mail fit the screen', async () => {
    const screen = await abrir(<Admin />);
    await screen.getByRole('button', { name: 'Mail', exact: true }).click();
    await screen.getByRole('button', { name: `Editar ${DOMINIO.dominio}` }).click();
    const panel = document.querySelector('aside');
    await quieto();
    await foto('admin-mail-panel');
    const r = panel.getBoundingClientRect();
    expect([r.left >= 0, r.right <= ancho]).toEqual([true, true]);
    nadaCortado(panel);
  });
});

describe('computer', () => {
  it('Calendario opens on the week and Cálculos edits in the table', async () => {
    let screen = await abrirEn(1366, 768, 'light', <OdooCalendario />, `/?fecha=${DIA}`);
    await expect.element(screen.getByRole('button', { name: 'Semana', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await screen.unmount();
    screen = await abrirEn(1366, 768, 'light', <Calculos />);
    await screen.getByRole('button', { name: 'Editar' }).first().click();
    expect(document.querySelector('.modal-tesla')).toBe(null);
    expect(conDatos()[0].querySelectorAll('tbody tr:first-of-type .edit-input')).toHaveLength(10);
  });
});
