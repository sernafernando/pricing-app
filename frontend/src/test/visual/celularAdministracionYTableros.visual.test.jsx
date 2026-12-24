/**
 * The pages whose windows or controls could not be used on a phone (tablas-celular, phones 9): Administración, RRHH,
 * the Tienda Nube and Fuera de ML dashboards with "Gestionar Offsets", alerts, ML questions, Vinculaciones TN and Nuevo
 * tactical; and the tables without a pinned column left in Tienda, Envíos Flex and Admin. Each page fits the screen,
 * its windows open whole with their buttons in reach, and its tables slide under the column that names the row. Real
 * pages and CSS, real Chromium; the data is invented (`celularAdministracionYTablerosDatos.json`).
 *
 *   VITE_CELULAR_SHOTS_DIR=<dir> run_tests.sh frontend src/test/visual/celularAdministracionYTableros.visual.test.jsx
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import { llegaAlFinal, nadaCortado, quieto, seToca, sinAnchoDeMas } from './celularHelpers';
import DATOS from './celularAdministracionYTablerosDatos.json';
import api from '../../services/api';
import PanelRoles from '../../components/PanelRoles';
import TabEnviosFlex from '../../components/TabEnviosFlex';
import AdministracionBancos from '../../pages/AdministracionBancos';
import AdministracionCaja from '../../pages/AdministracionCaja';
import AdministracionImpuestos from '../../pages/AdministracionImpuestos';
import AdministracionProveedores from '../../pages/AdministracionProveedores';
import CuponesCampanias from '../../pages/CuponesCampanias';
import DashboardTiendaNube from '../../pages/DashboardTiendaNube';
import DashboardVentasFuera from '../../pages/DashboardVentasFuera';
import GestionAlertas from '../../pages/GestionAlertas';
import MLQuestions from '../../pages/MLQuestions';
import RRHHCuentaCorriente from '../../pages/RRHHCuentaCorriente';
import RRHHHorarios from '../../pages/RRHHHorarios';
import RRHHPresentismo from '../../pages/RRHHPresentismo';
import TacticalNuevo from '../../pages/TacticalNuevo';
import Tienda from '../../pages/Tienda';
import VinculacionesTN from '../../pages/VinculacionesTN';

const tienePermiso = () => true;
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ permisos: [], tienePermiso, tieneAlgunPermiso: tienePermiso, cargandoPermisos: false }) }));

vi.mock('../../contexts/SSEContext', () => ({ useSSE: () => ({ subscribe: () => () => {}, subscribeOpen: () => () => {}, isDegraded: () => false, connected: false }) }));

const SHOTS_DIR = import.meta.env.VITE_CELULAR_SHOTS_DIR;
const shot = async (name) => {
  if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/${name}.png` });
};

const ENVIO = { shipping_id: '40000000001', mlreceiver_name: 'Persona Inventada', mluser_nickname: 'USUARIO.INVENTADO', mlstreet_name: 'Avenida Inventada', mlstreet_number: '1234', mlzip_code: '1405', mlcity_name: 'Localidad inventada', cordon: 'Cordón 1', mlstatus: 'ready_to_ship', fecha_envio: '2026-12-23', costo_envio: 4590.5 };
const HERRAMIENTAS = [1, 2].map((id) => ({ id, descripcion: 'Notebook inventada de 14 pulgadas', codigo_inventario: `INV-000${id}`, cantidad: 1, fecha_asignacion: '2026-12-01', estado: 'asignado', observaciones: 'Observación inventada bastante larga' }));
const MOVIMIENTOS = [1, 2].map((id) => ({ id, fecha: '2026-12-09', detalle: 'Pago inventado a un proveedor inventado', tipo: id === 1 ? 'ingreso' : 'egreso', monto: 1284500.55, saldo_posterior: 2284500.55, categoria_nombre: 'Categoría inventada', tags: [{ id: 1, nombre: 'Tag inventado', color: null }], origen: 'manual', documentos_count: 1, entidad_id: null }));
const FACTURA = { items: [], total: 0 };
const RESPUESTAS = [
  [/^\/etiquetas-envio$/, [ENVIO, { ...ENVIO, shipping_id: '40000000002' }]],
  [/^\/rrhh\/herramientas\//, HERRAMIENTAS],
  [/^\/administracion-caja\/cajas\/\d+\/movimientos$/, { items: MOVIMIENTOS, movimientos: MOVIMIENTOS, total: 2, total_ingresos: 1284500.55, total_egresos: 1284500.55, resumen: { total_ingresos: 1284500.55, total_egresos: 1284500.55 } }],
  [/^\/administracion-caja\/cajas\/\d+$/, DATOS['/administracion-caja/cajas'][0]],
  [/^\/sell-in\/facturas/, FACTURA],
  [/^\/roles\/\d+\/permisos$/, DATOS['/roles/1000/permisos']],
];

/** Whatever the page writes: opening, sliding and tapping a row must leave it empty. */
let escrituras;
beforeEach(() => {
  escrituras = [];
  window.localStorage.clear();
  window.localStorage.setItem('token', 'x');
  window.localStorage.setItem('tienda.vistaNueva', '0');
  api.defaults.adapter = async (config) => {
    const ruta = config.url.split('?')[0];
    if (config.method !== 'get') escrituras.push(`${config.method} ${ruta}`);
    const data = RESPUESTAS.find(([patron]) => patron.test(ruta))?.[1] ?? DATOS[ruta] ?? [];
    return { data: structuredClone(data), status: 200, statusText: 'OK', headers: {}, config };
  };
});
afterEach(() => vi.restoreAllMocks());

const VENTANA = '.modal-tesla, [class*="_modalContent"], [class*="_modal_"]:not(section), [role="dialog"]';
const conDatos = (raiz = document) => [...raiz.querySelectorAll('table')].filter((t) => t.querySelector('tbody tr > td:not([colspan])'));

describe.each([
  [360, 640, 'dark'],
  [390, 844, 'light'],
])('phone %ix%i %s', (ancho, alto, theme) => {
  const abrir = async (ui, ruta = '/') => {
    await page.viewport(ancho, alto);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    return render(<MemoryRouter initialEntries={[ruta]}>{ui}</MemoryRouter>);
  };
  const foto = (nombre) => shot(`${nombre}-${ancho}`);
  const toca = async (screen, boton) => {
    const el = screen.getByRole(boton.rol ?? 'button', { name: boton.nombre ?? boton, exact: boton.exacto }).first();
    await expect.element(el).toBeVisible();
    el.element().click();
  };
  /** Each table reaches its last column with the name of the row in sight. `columnas`: the header of each one. */
  const revisarTablas = async (nombre, columnas) => {
    await expect.poll(() => conDatos().length, { timeout: 4000 }).toBe(columnas.length);
    await quieto();
    sinAnchoDeMas();
    await foto(nombre);
    columnas.forEach((columna, i) => llegaAlFinal(columna, conDatos()[i]));
    sinAnchoDeMas();
    await foto(`${nombre}-final`);
  };
  /** The window is whole, no field is cut or over another one, and each button can be brought under the thumb. */
  const revisarVentana = async (nombre, botones) => {
    await expect.poll(() => document.querySelector(VENTANA)).not.toBeNull();
    await quieto();
    const caja = [...document.querySelectorAll(VENTANA)].filter((v) => !v.parentElement.closest(VENTANA)).at(-1);
    await foto(nombre);
    const r = caja.getBoundingClientRect();
    expect(r.left).toBeGreaterThanOrEqual(0);
    expect(r.right).toBeLessThanOrEqual(ancho);
    expect(r.top).toBeGreaterThanOrEqual(0);
    expect(r.bottom).toBeLessThanOrEqual(alto);
    sinAnchoDeMas();
    nadaCortado(caja);
    const campos = [...caja.querySelectorAll('input:not([type="checkbox"], [type="radio"], [type="color"]), select, textarea')].map((e) => e.getBoundingClientRect()).filter((c) => c.width);
    campos.forEach((a, i) => campos.slice(i + 1).forEach((b) => {
      expect(Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1).toBe(false);
    }));
    for (const texto of botones) {
      const boton = [...caja.querySelectorAll('button')].find((b) => [b.textContent, b.getAttribute('aria-label')].some((t) => t?.trim().startsWith(texto)));
      expect(boton, texto).toBeDefined();
      boton.scrollIntoView({ block: 'nearest' });
      // The design's disabled button lets the pointer through: only its place can be checked.
      if (boton.disabled) expect(boton.getBoundingClientRect().bottom, texto).toBeLessThanOrEqual(alto);
      else seToca(boton);
    }
    expect(escrituras).toEqual([]);
  };
  /** A tap on the row's name opens it whole. */
  const abreFila = async (nombre, tabla, columna, textos) => {
    tabla.parentElement.scrollLeft = 0;
    tabla.querySelector(`tbody tr:has(> td:not([colspan])) > :nth-child(${columna})`).click();
    await expect.poll(() => document.querySelector('[role="dialog"] dl')).not.toBeNull();
    await quieto();
    await foto(nombre);
    const hoja = document.querySelector('[role="dialog"]:has(dl)');
    for (const texto of textos) expect(hoja.textContent).toContain(texto);
    expect(escrituras).toEqual([]);
  };

  it('Caja: its buttons fit, and its windows and movements too', async () => {
    const screen = await abrir(<AdministracionCaja />);
    for (const nombre of ['Categorías', 'Tags', 'Sincronizar Sheets', 'Nueva Caja']) await expect.element(screen.getByRole('button', { name: nombre })).toBeVisible();
    await foto('caja');
    sinAnchoDeMas();
    await toca(screen, 'Sincronizar Sheets');
    await revisarVentana('caja-sincronizar', ['Cancelar', 'Iniciar Sincronización']);
    await toca(screen, 'Cancelar');
    await toca(screen, 'Nueva Caja');
    await revisarVentana('caja-nueva', ['Cancelar', 'Crear Caja']);
    await toca(screen, 'Cancelar');
    await screen.getByText('Laura Gómez').first().click();
    await revisarTablas('caja-movimientos', ['Detalle']);
    await toca(screen, 'Nuevo Movimiento');
    await revisarVentana('caja-movimiento', ['Ingreso', 'Egreso', 'Cancelar', 'Registrar Ingreso']);
  });

  it('Bancos: the cards take the width, and Nueva Cuenta has one field under the other', async () => {
    const screen = await abrir(<AdministracionBancos />);
    await expect.poll(() => document.querySelector('[class*="_grid_"]')).not.toBeNull();
    await foto('bancos');
    sinAnchoDeMas();
    await toca(screen, /Nueva Cuenta/);
    await revisarVentana('bancos-nueva', ['Cancelar', 'Crear Cuenta']);
  });

  it('Impuestos: header, window and both tables', async () => {
    const screen = await abrir(<AdministracionImpuestos />);
    await expect.poll(() => conDatos().length).toBeGreaterThan(0);
    await revisarTablas('impuestos', conDatos().map(() => 'Nombre'));
    await toca(screen, { nombre: 'Nuevo', exacto: true });
    await revisarVentana('impuestos-nuevo', ['Cancelar', 'Crear']);
    await toca(screen, 'Cancelar');
    await toca(screen, { rol: 'tab', nombre: /Padrón/ });
    await revisarTablas('impuestos-padron', ['Nombre']);
    // A switch keeps its shape, and answers around it too.
    const llave = screen.getByRole('switch').element();
    llave.scrollIntoView({ block: 'center' });
    const r = llave.getBoundingClientRect();
    expect([r.width, r.height]).toEqual([40, 22]);
    expect(document.elementFromPoint(r.left + 20, r.bottom + 6)).toBe(llave);
  });

  it('Proveedores: Nuevo Proveedor has one field under the other', async () => {
    const screen = await abrir(<AdministracionProveedores />);
    await toca(screen, /Nuevo/);
    await revisarVentana('proveedores-nuevo', ['Cancelar', 'Crear Proveedor']);
  });

  it('RRHH, Cuenta corriente: tables and windows', async () => {
    const screen = await abrir(<RRHHCuentaCorriente />);
    await revisarTablas('rrhh-cuentas', ['Empleado']);
    await toca(screen, /Liquidación/);
    await revisarVentana('rrhh-liquidacion', ['Cerrar', 'Ejecutar Liquidación']);
    document.querySelector('.btn-close-tesla').click();
    await toca(screen, 'Herramientas');
    await screen.getByRole('combobox').selectOptions(screen.getByRole('combobox').element().options[1].value);
    await revisarTablas('rrhh-herramientas', ['Descripción']);
    await toca(screen, 'Asignar Herramienta');
    await revisarVentana('rrhh-asignar', ['Cancelar', 'Asignar']);
  });

  it('RRHH, Horarios: cards, tables and windows', async () => {
    const screen = await abrir(<RRHHHorarios />);
    await revisarTablas('horarios-fichadas', ['Empleado']);
    await toca(screen, /Fichada Manual/);
    await revisarVentana('horarios-fichada', ['Cancelar', 'Registrar']);
    await toca(screen, 'Cancelar');
    await toca(screen, 'Horarios');
    await expect.poll(() => document.querySelector('[class*="_horarioCard_"]')).not.toBeNull();
    await foto('horarios-tarjetas');
    sinAnchoDeMas();
    nadaCortado(document.querySelector('[class*="_horarioCard_"]'));
    await toca(screen, /Nuevo Horario/);
    await revisarVentana('horarios-nuevo', ['Cancelar', 'Crear']);
    await toca(screen, 'Cancelar');
    await toca(screen, 'Excepciones');
    await revisarTablas('horarios-excepciones', ['Descripción']);
    await toca(screen, /Nueva Excepción/);
    await revisarVentana('horarios-excepcion', ['Cancelar', 'Crear']);
    await toca(screen, 'Cancelar');
    await toca(screen, /Hikvision/);
    await revisarTablas('horarios-hikvision', ['Nombre en dispositivo']);
  });

  it('RRHH, Presentismo: windows, the menu of a day and Casos ART', async () => {
    const screen = await abrir(<RRHHPresentismo />);
    await revisarTablas('presentismo', ['Empleado']);
    await toca(screen, 'Cargar por rango');
    await revisarVentana('presentismo-rango', ['Cerrar', 'Aplicar rango']);
    await toca(screen, { nombre: 'Cerrar', exacto: true });
    // The last day of the row: its menu used to open past the edge.
    const dias = [...conDatos()[0].querySelectorAll('tbody tr:first-child td')];
    dias.at(-2).querySelector('[class*="_cellWrapper_"]').click();
    await expect.poll(() => document.querySelector('[class*="_dropdownPhone_"]')).not.toBeNull();
    await foto('presentismo-dia');
    document.querySelectorAll('[class*="_dropdownPhone_"] button').forEach(seToca);
    document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    await toca(screen, 'Registro de horarios');
    await revisarVentana('presentismo-registro', ['Cancelar', 'Generar']);
    await toca(screen, 'Cancelar');
    await toca(screen, 'Casos ART');
    await revisarTablas('presentismo-art', ['Empleado']);
    await toca(screen, /Nuevo Caso/);
    await revisarVentana('presentismo-caso', ['Cancelar', 'Guardar']);
  });

  it.each([
    ['tn', DashboardTiendaNube, 'Operaciones', 'Producto'],
    ['fuera', DashboardVentasFuera, /Operaciones/, 'Producto'],
  ])('dashboard %s: tabs, tables and Gestionar Offsets', async (nombre, Pagina, solapa, columna) => {
    const screen = await abrir(<Pagina />);
    await revisarTablas(`dash-${nombre}`, ['Descripción', 'Descripción']);
    await toca(screen, solapa);
    await revisarTablas(`dash-${nombre}-operaciones`, [columna]);
    await toca(screen, 'Rentabilidad');
    await toca(screen, /Gestionar Offsets/);
    await revisarVentana(`dash-${nombre}-offsets`, ['×', 'Cerrar']);
    const offsets = () => conDatos(document.querySelector('[class*="_modalOverlay_"]'))[0];
    await expect.poll(offsets).toBeDefined();
    llegaAlFinal('Aplica a', offsets());
  });

  it('Alertas: the limit row wraps, the table slides under the title and Nueva Alerta fits', async () => {
    const screen = await abrir(<GestionAlertas />);
    await revisarTablas('alertas', ['Título']);
    await toca(screen, '+ Nueva Alerta');
    await revisarVentana('alertas-nueva', ['✕', 'Cancelar', 'Crear']);
  });

  it('ML questions: its tabs slide, Pendientes slides under the buyer and Crear pendiente fits', async () => {
    const screen = await abrir(<MLQuestions />);
    await expect.element(screen.getByRole('button', { name: 'Configuración' })).toBeInTheDocument();
    await quieto();
    await foto('ml-preguntas');
    sinAnchoDeMas();
    await toca(screen, 'Mensajes');
    await quieto();
    await foto('ml-mensajes');
    sinAnchoDeMas();
    await toca(screen, 'Pendientes');
    await revisarTablas('ml-pendientes', ['Pack / Comprador']);
    await toca(screen, /Crear pendiente|manual/i);
    await revisarVentana('ml-crear', ['Cancelar', 'Crear']);
    await toca(screen, 'Cancelar');
    await toca(screen, 'Configuración');
    await quieto();
    await foto('ml-config');
    sinAnchoDeMas();
  });

  it('Vinculaciones TN: every tab, and its windows', async () => {
    await abrir(<VinculacionesTN />);
    await expect.poll(() => conDatos().length).toBe(1);
    const tabs = [...document.querySelectorAll('[role="tab"]')].map((t) => t.textContent);
    for (const [i, texto] of tabs.entries()) {
      document.querySelectorAll('[role="tab"]')[i].click();
      await expect.poll(() => conDatos().length).toBeGreaterThan(0);
      await quieto();
      await foto(`vinc-${i}`);
      sinAnchoDeMas();
      conDatos().forEach((tabla) => {
        const fija = [...tabla.querySelectorAll('thead th')].find((th) => getComputedStyle(th).position === 'sticky');
        expect(fija, texto).toBeDefined();
        llegaAlFinal(fija.textContent.trim(), tabla);
      });
    }
    document.querySelectorAll('[role="tab"]')[0].click();
    await expect.poll(() => conDatos().length).toBe(1);
    const accion = [...conDatos()[0].querySelectorAll('tbody button')].find((b) => /Cambiar|Vincular/.test(b.textContent));
    accion.click();
    await revisarVentana('vinc-accion', ['Cancelar']);
  });

  it('Nuevo tactical: the product picker takes the screen, with its buttons in reach', async () => {
    const screen = await abrir(<TacticalNuevo />, '/sell-in/tactical/nuevo?tipo=sell_in');
    await toca(screen, { nombre: '+ Producto' });
    await revisarVentana('tactical-picker', ['Cancelar', 'Agregar a la línea']);
    [...document.querySelectorAll('[role="dialog"] button')].find((b) => b.textContent === 'Cancelar').click();
    await expect.poll(() => document.querySelector('[role="dialog"]')).toBeNull();
    await foto('tactical');
    sinAnchoDeMas();
  });

  it('Tienda, old view: the table slides under the description and a row opens whole', async () => {
    await abrir(<Tienda />);
    await expect.poll(() => conDatos().length).toBe(1);
    const tabla = conDatos()[0];
    const titulo = tabla.querySelector('thead th:nth-child(3)').textContent.trim();
    await revisarTablas('tienda-vieja', [titulo]);
    await abreFila('tienda-vieja-fila', tabla, 3, [DATOS['/productos/tienda'].productos[0].codigo, '$1.284.500,55 Verificar costo']);
  });

  it('Envíos Flex: 17 columns under the addressee, and the calendar fits', async () => {
    const screen = await abrir(<div style={{ padding: 32 }}><TabEnviosFlex /></div>);
    await revisarTablas('flex', ['Destinatario']);
    await abreFila('flex-fila', conDatos()[0], 4, ['40000000001', '1405', 'Avenida Inventada 1234']);
    await toca(screen, { nombre: 'Cerrar', exacto: true });
    await toca(screen, 'Vista calendario');
    await quieto();
    await foto('flex-calendario');
    const apretados = [...document.querySelectorAll('[class*="_actions_"] button')].filter((b) => b.scrollWidth > b.clientWidth + 1);
    expect(apretados.map((b) => b.textContent)).toEqual([]);
    sinAnchoDeMas();
  });

  /** A finger's tap, as the browser does it: the focus moves too. */
  const tapDe = (el) => {
    el.scrollIntoView({ block: 'center', inline: 'center' });
    return userEvent.click(el);
  };
  const hoja = () => document.querySelector('[role="dialog"]:has(dl)');
  const celdaDe = (columna) => {
    const tabla = conDatos()[0];
    const i = [...tabla.querySelectorAll('thead th')].findIndex((th) => th.textContent.trim().startsWith(columna));
    expect(i, columna).toBeGreaterThanOrEqual(0);
    return tabla.querySelector('tbody tr:has(> td:not([colspan]))').children[i];
  };

  it('Tienda Nube, Operaciones: a tap edits each of its cells, and only the others open the row', async () => {
    const screen = await abrir(<DashboardTiendaNube />);
    await toca(screen, 'Operaciones');
    await expect.poll(() => document.querySelectorAll('table [class*="_editableCell_"]').length).toBeGreaterThan(9);
    const marcas = () => [...conDatos()[0].querySelectorAll('tbody tr:first-child [class*="_editableCell_"]:not([class*="_readOnly_"], [class*="_disabled_"])')];
    const total = marcas().length;
    expect(total).toBeGreaterThanOrEqual(10);
    for (let i = 0; i < total; i += 1) {
      const celda = () => marcas()[i];
      await tapDe(celda().querySelector('[class*="_display_"]'));
      await expect.poll(() => celda().querySelector('input, select')).not.toBeNull();
      expect(hoja()).toBeNull();
      expect(celda().contains(document.activeElement)).toBe(true);
      await userEvent.keyboard('{Escape}');
    }
    expect(escrituras).toEqual([]);
    await tapDe(celdaDe('Fecha'));
    await expect.poll(hoja).not.toBeNull();
  });

  it('Envíos Flex, Costo: a tap edits it in sight, and an unchanged cost is never saved', async () => {
    await abrir(<div style={{ padding: 32 }}><TabEnviosFlex /></div>);
    await expect.poll(() => conDatos().length).toBe(1);
    const campo = () => celdaDe('Costo').querySelector('input');
    const editar = async () => {
      await tapDe(celdaDe('Costo'));
      await expect.poll(campo).not.toBeNull();
      await expect.poll(() => document.activeElement === campo()).toBe(true);
      expect(hoja()).toBeNull();
    };
    await editar();
    const actual = campo().value;
    expect(actual).not.toBe('');
    // Out of the field (onto the row's name) with nothing typed, with the same number written again, and with Escape.
    await userEvent.click(celdaDe('Destinatario'));
    await expect.poll(hoja).not.toBeNull();
    expect(campo()).toBeNull();
    [...document.querySelectorAll('[role="dialog"] button')].find((b) => [b.textContent.trim(), b.getAttribute('aria-label')].includes('Cerrar')).click();
    await expect.poll(hoja).toBeNull();
    await editar();
    await userEvent.fill(campo(), Number(actual).toFixed(3));
    await userEvent.keyboard('{Enter}');
    await expect.poll(campo).toBeNull();
    await editar();
    await userEvent.fill(campo(), '99');
    await userEvent.keyboard('{Escape}');
    await expect.poll(campo).toBeNull();
    expect(escrituras).toEqual([]);
    // A new one is saved, once.
    await editar();
    await userEvent.fill(campo(), '4321');
    await userEvent.keyboard('{Enter}');
    await expect.poll(() => escrituras.length).toBe(1);
    expect(escrituras[0]).toMatch(/^put \/etiquetas-envio\/\d+\/costo$/);
  });

  it('Tienda, old view: Sugerido, Gremio, Web Transf. and the instalments are edited by a tap', async () => {
    const screen = await abrir(<Tienda />);
    await expect.poll(() => conDatos().length).toBe(1);
    const editaCon = async (columna) => {
      await tapDe(celdaDe(columna).querySelector('.editable-field, [title*="editar markup"], .gremio-container, .web-transf-markup'));
      await expect.poll(() => celdaDe(columna).querySelector('input'), columna).not.toBeNull();
      await quieto();
      expect(hoja(), columna).toBeNull();
      await foto(`tienda-edita-${columna.replace(/\W/g, '')}`);
    };
    for (const columna of ['Precio Sugerido', 'Precio Gremio', 'Web Transf.']) await editaCon(columna);
    await toca(screen, { nombre: 'Normal', exacto: true });
    for (const columna of ['3 Cuotas', '6 Cuotas', '9 Cuotas', '12 Cuotas']) await editaCon(columna);
    expect(escrituras).toEqual([]);
  });

  it('ML Ads, Cupones: its 12 columns slide under the campaign', async () => {
    await abrir(<CuponesCampanias />);
    await revisarTablas('cupones', ['Campaña', 'Orden']);
  });

  it('Admin, Roles: the permission stays while the roles slide', async () => {
    await abrir(<PanelRoles />);
    await expect.poll(() => conDatos().length).toBe(1);
    await quieto();
    await foto('roles');
    sinAnchoDeMas();
    const nombre = conDatos()[0].querySelector('tbody th[scope="row"]');
    const caja = conDatos()[0].parentElement;
    caja.scrollLeft = caja.scrollWidth;
    await foto('roles-final');
    expect(Math.abs(nombre.getBoundingClientRect().left - caja.getBoundingClientRect().left)).toBeLessThanOrEqual(2);
  });
});

it('a computer keeps the day menu beside its cell and the picker under its line', async () => {
  await page.viewport(1366, 768);
  setTheme('light');
  const grilla = await render(<MemoryRouter><RRHHPresentismo /></MemoryRouter>);
  await expect.poll(() => conDatos().length).toBe(1);
  const celda = conDatos()[0].querySelectorAll('tbody tr:first-child td')[1];
  celda.querySelector('[class*="_cellWrapper_"]').click();
  await expect.poll(() => document.querySelector('[class*="_dropdown_"]')).not.toBeNull();
  expect(document.querySelector('[class*="_dropdownPhone_"]')).toBeNull();
  expect(document.querySelector('[class*="_dropdown_"]').style.position).toBe('fixed');
  await grilla.unmount();
  const tactical = await render(<MemoryRouter initialEntries={['/sell-in/tactical/nuevo?tipo=sell_in']}><TacticalNuevo /></MemoryRouter>);
  await tactical.getByRole('button', { name: '+ Producto' }).first().click();
  expect(document.querySelector('[role="dialog"]').getBoundingClientRect().width).toBeLessThan(440);
});
