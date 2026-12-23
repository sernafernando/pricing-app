/**
 * Tienda Notebooks / PCs views (catalogo-notebooks-pcs L3-L6) at 1440 next to the expanded sidebar, in both themes:
 * one column per spec grouped by component, a row per item base with its variants in a spoiler (the specs that
 * differ from the base marked), the component filters in cascade, and the PCs view.
 * With `VITE_TIENDA_EQUIPOS_SHOTS_DIR` it captures each step.
 */
import { describe, it, expect, vi, beforeEach, afterAll } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { MemoryRouter } from 'react-router-dom';
import { setTheme } from './visualHelpers';
import api from '../../services/api';
import Tienda from '../../pages/Tienda';
import Sidebar from '../../components/Sidebar';
import layout from '../../components/AppLayout.module.css';

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, tieneAlgunPermiso: () => true, cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));
vi.mock('../../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

const SHOTS_DIR = import.meta.env.VITE_TIENDA_EQUIPOS_SHOTS_DIR;
const ROOT_ID = 'capturas-tienda-equipos-root';

const COLUMNAS_NB = [
  ['cpu_marca', 'Procesador', 'Marca'], ['cpu_linea', 'Procesador', 'Línea'], ['cpu_modelo', 'Procesador', 'Modelo'],
  ['ram_gb', 'Memoria', 'Capacidad', 'GB'], ['ram_tipo', 'Memoria', 'Tipo'],
  ['pantalla_pulgadas', 'Pantalla', 'Tamaño', 'pulgadas'], ['pantalla_resolucion', 'Pantalla', 'Resolución'],
  ['disco_gb', 'Almacenamiento', 'Capacidad total', 'GB'], ['disco_tipo', 'Almacenamiento', 'Tipo'],
  ['so_nombre', 'Sistema operativo', 'Sistema'], ['so_edicion', 'Sistema operativo', 'Edición'],
  ['gpu_marca', 'Placa de video', 'Marca'], ['gpu_modelo', 'Placa de video', 'Modelo'],
].map(([nombre, grupo, etiqueta, unidad = null]) => ({
  nombre, grupo, etiqueta, unidad, tipo: unidad ? 'numerico' : 'categorico',
}));
const COLUMNAS_PC = [
  ['cpu_marca', 'Procesador', 'Marca'], ['cpu_modelo', 'Procesador', 'Modelo'],
  ['mother_marca', 'Mother', 'Marca'], ['mother_modelo', 'Mother', 'Modelo'],
  ['ram_gb', 'Memoria', 'Capacidad', 'GB'], ['disco_gb', 'Almacenamiento', 'Capacidad total', 'GB'],
  ['so_nombre', 'Sistema operativo', 'Sistema'], ['gpu_modelo', 'Placa de video', 'Modelo'],
  ['gabinete_marca', 'Gabinete', 'Marca'], ['fuente_watts', 'Fuente', 'Potencia', 'W'],
].map(([nombre, grupo, etiqueta, unidad = null]) => ({
  nombre, grupo, etiqueta, unidad, tipo: unidad ? 'numerico' : 'categorico',
}));

const TUF = {
  cpu_marca: 'AMD', cpu_linea: 'Ryzen 7', cpu_modelo: '7435HS', ram_gb: 16, ram_tipo: 'DDR5', pantalla_pulgadas: 15.6,
  pantalla_resolucion: '1920x1080', disco_gb: 512, disco_tipo: 'SSD', so_nombre: 'FreeDOS', so_edicion: null,
  gpu_marca: 'NVIDIA', gpu_modelo: 'RTX 3050',
};
const V15 = {
  cpu_marca: 'Intel', cpu_linea: 'Core i5', cpu_modelo: '13420H', ram_gb: 8, ram_tipo: 'DDR5', pantalla_pulgadas: 15.6,
  pantalla_resolucion: '1920x1080', disco_gb: 512, disco_tipo: 'SSD', so_nombre: 'FreeDOS', so_edicion: null,
  gpu_marca: null, gpu_modelo: null,
};
const HP = {
  ...V15, cpu_linea: 'Core i7', cpu_modelo: '1355U', ram_gb: 16, pantalla_pulgadas: 15.6, so_nombre: 'Windows',
  so_edicion: 'Home', disco_gb: 1024,
};

const miembro = (item_id, codigo, descripcion, specs, stock = 3) => ({
  item_id, codigo, descripcion, marca: descripcion.split(' ')[1], stock, specs, coincide: true,
});

const NOTEBOOKS = [
  {
    base: miembro(4766, '4711636592352', 'NB ASUS TUF A15 R7-7435HS 16GB 512GB RTX3050 15.6" FREE DOS', TUF, 4),
    variantes: [
      miembro(4768, '4711636592352-1TWH', 'NB ASUS TUF A15 R7-7435HS 16GB 1TB RTX3050 15.6" W11H', { ...TUF, disco_gb: 1024, so_nombre: 'Windows', so_edicion: 'Home' }, 2),
      miembro(4769, '4711636592352-32', 'NB ASUS TUF A15 R7-7435HS 32GB 512GB RTX3050 15.6" FREE DOS', { ...TUF, ram_gb: 32 }, 1),
      miembro(4770, '4711636592352-WP', 'NB ASUS TUF A15 R7-7435HS 16GB 512GB RTX3050 15.6" W11P', { ...TUF, so_nombre: 'Windows', so_edicion: 'Pro' }, 0),
    ],
  },
  {
    base: miembro(5120, '197529888123', 'NB LENOVO V15 G4 I5-13420H 8GB 512GB 15.6" FREE DOS', V15, 6),
    variantes: [
      miembro(5121, '197529888123-16', 'NB LENOVO V15 G4 I5-13420H 16GB 512GB 15.6" FREE DOS', { ...V15, ram_gb: 16 }, 2),
    ],
  },
  { base: miembro(6001, '198122334455', 'NB HP 250 G10 I7-1355U 16GB 1TB 15.6" W11H', HP, 2), variantes: [] },
];

const PCS = [
  {
    base: miembro(7001, 'PCGAUSS-R5-01', 'PC ARMADA GAUSS RYZEN 5 5600G 16GB 480GB A520M', {
      cpu_marca: 'AMD', cpu_modelo: '5600G', mother_marca: 'ASUS', mother_modelo: 'PRIME A520M-K', ram_gb: 16,
      disco_gb: 480, so_nombre: 'FreeDOS', gpu_modelo: null, gabinete_marca: 'SENTEY', fuente_watts: 500,
    }, 3),
    variantes: [],
  },
  {
    base: miembro(7002, 'PCGAUSS-I5-02', 'PC ARMADA GAUSS CORE I5 12400F 32GB 1TB RTX 4060 B760M', {
      cpu_marca: 'Intel', cpu_modelo: '12400F', mother_marca: 'MSI', mother_modelo: 'PRO B760M-E', ram_gb: 32,
      disco_gb: 1024, so_nombre: 'Windows', gpu_modelo: 'RTX 4060', gabinete_marca: 'THERMALTAKE', fuente_watts: 650,
    }, 1),
    variantes: [],
  },
];

const opcion = (valor, cantidad, seleccionado = false) => ({ valor, cantidad, seleccionado });
const FACETAS = [
  { campo: 'cpu_marca', grupo: 'Procesador', etiqueta: 'Marca', opciones: [opcion('AMD', 4), opcion('Intel', 3)] },
  { campo: 'cpu_linea', grupo: 'Procesador', etiqueta: 'Línea', opciones: [opcion('Core i5', 2), opcion('Core i7', 1), opcion('Ryzen 7', 4)] },
  { campo: 'cpu_modelo', grupo: 'Procesador', etiqueta: 'Modelo', opciones: [opcion('1355U', 1), opcion('13420H', 2), opcion('7435HS', 4)] },
  { campo: 'ram_gb', grupo: 'Memoria', etiqueta: 'Capacidad', opciones: [opcion(8, 1), opcion(16, 4), opcion(32, 1)] },
  { campo: 'disco_gb', grupo: 'Almacenamiento', etiqueta: 'Capacidad total', opciones: [opcion(512, 5), opcion(1024, 2)] },
  { campo: 'so_nombre', grupo: 'Sistema operativo', etiqueta: 'Sistema', opciones: [opcion('FreeDOS', 4), opcion('Windows', 3)] },
];

const tiendaRow = ({ item_id, codigo, descripcion, marca, stock }, i) => ({
  item_id, codigo, descripcion, marca, stock,
  categoria: 'NOTEBOOKS', subcategoria: 'Notebooks', moneda_costo: 'USD', costo: 520 + i * 35, costo_ars: (520 + i * 35) * 1000,
  costo_si: { costo: 520 + i * 35, moneda: 'USD', fuente: 'costo_si', desde: '2026-11-01', tipo_cambio: 1000, tipo_cambio_fecha: '2026-12-01', costo_ars: (520 + i * 35) * 1000 },
  precio_lista_ml: 1150000 + i * 60000, markup: 12.4,
  participa_rebate: false, precio_sugerido_sin_iva: 820000 + i * 40000, precio_sugerido_con_iva: 992200 + i * 48400,
  markup_sugerido_total: 18, markup_sugerido_valor: 5, precio_gremio_sin_iva: 700000 + i * 35000,
  precio_gremio_con_iva: 847000 + i * 42350, markup_gremio: 9.5, participa_web_transferencia: true,
  porcentaje_markup_web: 6, precio_web_transferencia: 960000 + i * 50000, markup_web_real: 14.2,
  color_marcado_tienda: null, iva: 21, sell_in_out: null,
});
const TIENDA = [...NOTEBOOKS, ...PCS]
  .flatMap((g) => [g.base, ...g.variantes])
  .map(tiendaRow);

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(api, 'get').mockImplementation((url, config) => {
    if (url === '/catalogo-equipos') {
      const pc = config.params.tipo === 'pc';
      const grupos = pc ? PCS : NOTEBOOKS;
      return Promise.resolve({
        data: {
          total: grupos.length, page: 1, page_size: 20, columnas: pc ? COLUMNAS_PC : COLUMNAS_NB, grupos,
          facetas: pc ? FACETAS.filter((f) => f.campo !== 'cpu_linea') : FACETAS,
        },
      });
    }
    if (url === '/productos/tienda') {
      const ids = (config.params.item_ids ?? '').split(',');
      const productos = TIENDA.filter((p) => ids.includes(String(p.item_id)));
      return Promise.resolve({ data: { productos, total: productos.length } });
    }
    if (url === '/pricing-constants/actual') return Promise.resolve({ data: { costo_d_porcentaje: 7.2 } });
    if (url === '/tipo-cambio-hoy') return Promise.resolve({ data: { tipo_cambio: 1000 } });
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url === '/markups-tienda/config/markup_web_tarjeta') return Promise.resolve({ data: { valor: 22 } });
    if (url === '/ml-publications/layouts/tienda') return Promise.resolve({ data: { columns: null, preset_activo_id: null } });
    if (url === '/ml-publications/presets') return Promise.resolve({ data: [] });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms') || url === '/offsets-ganancia' || url.startsWith('/equipos')) {
      return Promise.resolve({ data: [] });
    }
    if (url === '/marcas') return Promise.resolve({ data: { marcas: [] } });
    if (url === '/subcategorias') return Promise.resolve({ data: { categorias: [] } });
    return Promise.resolve({ data: {} });
  });
});

afterAll(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

const shot = async (name) => {
  if (!SHOTS_DIR) return;
  await page.screenshot({ path: `${SHOTS_DIR}/${name}.png`, element: document.getElementById(ROOT_ID) });
};

const renderTienda = () =>
  render(
    <MemoryRouter initialEntries={['/tienda']}>
      <div id={ROOT_ID} className={layout.appLayout} style={{ height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div className={layout.mainWrapper} data-sidebar-expanded="true" data-sidebar-hidden="false">
          <main className={layout.mainContent} style={{ marginTop: 0 }}>
            <Tienda />
          </main>
        </div>
      </div>
    </MemoryRouter>,
  );

const fila = (codigo) => [...document.querySelectorAll('tbody tr')].find((tr) => tr.textContent.includes(codigo));

describe.each(['light', 'dark'])('Tienda Notebooks / PCs views, %s theme', (theme) => {
  beforeEach(async () => {
    await page.viewport(1440, 1000);
    setTheme(theme);
  });

  it('shows the spec columns, the variants spoiler with the differences marked and the cascading filters', async () => {
    localStorage.setItem('tienda.vistaNueva', '1');
    localStorage.setItem('tienda.vistaEquipos', 'notebook');
    await renderTienda();
    await expect.element(page.getByText('NB ASUS TUF A15 R7-7435HS 16GB 512GB RTX3050 15.6" FREE DOS')).toBeVisible();
    expect(fila('4711636592352').querySelector('td[data-column="spec_cpu_modelo"]').textContent).toBe('7435HS');
    expect(fila('4711636592352-1TWH')).toBeUndefined();
    await shot(`01-notebooks-bases-1440-${theme}`);

    await userEvent.click(page.getByRole('button', { name: 'Ver 3 variantes' }));
    await expect.element(page.getByText('NB ASUS TUF A15 R7-7435HS 16GB 1TB RTX3050 15.6" W11H')).toBeVisible();
    const variante = fila('4711636592352-1TWH');
    expect(variante.querySelector('td[data-column="spec_disco_gb"] [data-diff]').dataset.diff).toBe('distinto');
    expect(variante.querySelector('td[data-column="spec_cpu_modelo"] [data-diff]').dataset.diff).toBe('igual');
    await shot(`02-notebooks-variantes-1440-${theme}`);

    await userEvent.click(page.getByRole('button', { name: /^Procesador/ }));
    await expect.element(page.getByRole('group', { name: 'Procesador' })).toBeVisible();
    await shot(`03-notebooks-filtro-procesador-1440-${theme}`);
    await userEvent.keyboard('{Escape}');

    await userEvent.click(page.getByRole('group', { name: 'Catálogo' }).getByRole('button', { name: 'PCs' }));
    await expect.element(page.getByText('PC ARMADA GAUSS RYZEN 5 5600G 16GB 480GB A520M')).toBeVisible();
    expect(fila('PCGAUSS-R5-01').querySelector('td[data-column="spec_mother_modelo"]').textContent).toBe('PRIME A520M-K');
    await shot(`04-pcs-1440-${theme}`);
  });
});
