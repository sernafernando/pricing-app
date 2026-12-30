/**
 * "ABM de productos" (abm-productos T8) with the approved mock's own data: the list and the ficha (General and Specs
 * técnicas) fit desktop and phone widths in both themes with no horizontal page scroll. Real Chromium geometry.
 *
 * The phone viewport is tall because the browser runner only paints the viewport: a full-page shot of a short one
 * leaves the ficha blank. Screenshots are written only when `VITE_ABM_PRODUCTOS_SHOTS_DIR` is set (a DEV aid to put
 * the real screen next to the mock, never a committed baseline).
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from 'vitest-browser-react';
import { page, userEvent } from 'vitest/browser';
import { setTheme } from './visualHelpers';
import AbmProductos from '../../pages/AbmProductos';
import {
  productoCategoriasAPI,
  productoImagenesAPI,
  productoMaestroAPI,
  productoMarcasAPI,
  productoSpecsAPI,
  productoTnVinculosAPI,
} from '../../services/api';
import { CAMPOS_SPECS, CATEGORIAS, HISTORIAL_HERENCIA, IMAGENES, LISTA, MAESTRO, MARCAS, PREVIA_HERENCIA, SPECS_4874, SPECS_BASE, SPECS_BASE_SUELTAS, SPECS_VARIANTE, TOTALES, VINCULOS } from './abmProductosFixtures';

// The page asks one permission (nubimetrics.ver, the ficha's Mercado tab): without it, the ficha as before.
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => false, cargandoPermisos: false }),
}));

vi.mock('../../services/api', () => ({
  // The product ficha's Mercado tab (Nubimetrics) asks only on a click: never here.
  nubimetricsAPI: { mercado: vi.fn() },
  // The product ficha reads its costo SI override (costo-si-override): none, read-only.
  costoSiOverrideAPI: {
    leer: vi.fn(() =>
      Promise.resolve({
        data: {
          moneda: 'USD',
          inicio: null,
          costo_si_actual: null,
          puede_editar: false,
          vigente_id: null,
          overrides: [],
          opciones: { sell_in_alcances: [], sell_in_lineas: [], sell_out_tipos: [], sell_out_campanas: [] },
        },
      }),
    ),
    crear: vi.fn(),
    anular: vi.fn(),
  },
  default: { get: vi.fn() },
  productoMaestroAPI: { listar: vi.fn(), leer: vi.fn(), guardar: vi.fn() },
  productoSpecsAPI: {
    leer: vi.fn(), guardar: vi.fn(), soltar: vi.fn(), precargar: vi.fn(), valores: vi.fn(), campos: vi.fn(),
    previaHerencia: vi.fn(() => Promise.resolve({ data: { codigo: 'x', variantes: [] } })), cambiarHerencia: vi.fn(), historialHerencia: vi.fn(() => Promise.resolve({ data: [] })), deshacerHerencia: vi.fn(),
  },
  productoImagenesAPI: { leer: vi.fn(), subirFoto: vi.fn(), subirLogo: vi.fn(), volverAlLogoDeFabrica: vi.fn(), marcarPantalla: vi.fn(), foto: vi.fn(), imagen: vi.fn(), zip: vi.fn() },
  productoTnVinculosAPI: { leer: vi.fn(), candidatos: vi.fn(), vincular: vi.fn() },
  productoMarcasAPI: { listar: vi.fn() },
  productoCategoriasAPI: { listar: vi.fn() },
}));

const SHOTS_DIR = import.meta.env.VITE_ABM_PRODUCTOS_SHOTS_DIR;

beforeEach(() => {
  productoMaestroAPI.listar.mockImplementation((params) => {
    const items = params.tipo ? LISTA.filter((r) => r.tipo === params.tipo) : LISTA;
    return Promise.resolve({ data: { total: TOTALES[params.tipo ?? 'todos'], items: params.limit === 1 ? [] : items } });
  });
  productoMaestroAPI.leer.mockImplementation((id) => Promise.resolve({ data: MAESTRO[id] ?? MAESTRO[455] }));
  productoTnVinculosAPI.leer.mockImplementation((id) => Promise.resolve({ data: VINCULOS[id] ?? VINCULOS[4874] }));
  productoSpecsAPI.leer.mockResolvedValue({ data: SPECS_4874 });
  productoSpecsAPI.campos.mockResolvedValue({ data: CAMPOS_SPECS });
  productoSpecsAPI.valores.mockResolvedValue({ data: [] });
  productoMarcasAPI.listar.mockResolvedValue({ data: MARCAS });
  productoCategoriasAPI.listar.mockResolvedValue({ data: CATEGORIAS });
});

// A drawn notebook on white: the real photos are not public.
const notebook = (pantalla, alto = 1000) =>
  new Blob(
    [
      `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="${alto}" viewBox="0 0 1200 ${alto}"><rect width="1200" height="${alto}" fill="white"/><rect x="170" y="50" width="860" height="560" fill="dimgray"/><rect x="182" y="70" width="836" height="526" fill="${pantalla}"/><path d="M170 610h860l110 320H60z" fill="gray"/></svg>`,
    ],
    { type: 'image/svg+xml' },
  );

const sinScrollHorizontal = () => expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(window.innerWidth);

describe.each([
  { width: 1440, height: 1700, theme: 'light' },
  { width: 1440, height: 1700, theme: 'dark' },
  { width: 390, height: 4400, theme: 'light' },
  { width: 390, height: 4400, theme: 'dark' },
])('ABM de productos at $width px, $theme', ({ width, height, theme }) => {
  it('shows the list and the General ficha, then the specs, without horizontal page scroll', async () => {
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const screen = await render(<AbmProductos />);

    await userEvent.click(screen.getByText('Adaptador Bluetooth 5.0 TP-Link UB500 Nano USB', { exact: true }).first());
    await expect.element(screen.getByText('GBP: BLUETOOTH TPLINK NANO USB UB500 BT 5.0')).toBeVisible();
    await expect.element(screen.getByText('Automático por SKU')).toBeVisible();
    await expect
      .element(screen.getByLabelText('Descripción web'))
      .toHaveAttribute('placeholder', 'Sin descripción en Tienda Nube: llega con la sincronización de TN');
    sinScrollHorizontal();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/real-general-${width}-${theme}.png`, fullPage: true });

    await userEvent.click(screen.getByRole('tab', { name: /Notebooks/ }));
    await userEvent.click(screen.getByText('NB ASUS E1504FA 15.6" R5-40 8GB D5 512GB  FDOS (9921)').first());
    await userEvent.click(screen.getByRole('tab', { name: 'Specs técnicas 9 / 17' }));
    await expect.element(screen.getByRole('button', { name: 'Precargar de nuevo' })).toBeVisible();
    await expect.element(screen.getByLabelText('Pantalla Tamaño', { exact: true })).toHaveValue('15.6');
    sinScrollHorizontal();
    if (SHOTS_DIR) await page.screenshot({ path: `${SHOTS_DIR}/real-specs-${width}-${theme}.png`, fullPage: true });
  });

  const abrir = async (specs, tab) => {
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    productoSpecsAPI.leer.mockResolvedValue({ data: specs });
    const screen = await render(<AbmProductos />);
    await userEvent.click(screen.getByRole('tab', { name: /Notebooks/ }));
    await userEvent.click(screen.getByText('NB ASUS E1504FA 15.6" R5-40 8GB D5 512GB  FDOS (9921)').first());
    await userEvent.click(screen.getByRole('tab', { name: tab }));
    return screen;
  };
  const shot = (name) => (SHOTS_DIR ? page.screenshot({ path: `${SHOTS_DIR}/real-${name}-${width}-${theme}.png`, fullPage: true }) : null);

  it('shows which specs are fixed, by whom, and how to fix or release each one', async () => {
    const fijar = { pantalla_panel: { usuario: 'María Fernanda Etcheverry', fecha: '2026-12-30T15:00:00Z' }, ram_gb: null };
    const campos = SPECS_4874.campos.map((c) =>
      c.campo in fijar ? { ...c, valor: c.valor ?? 'IPS', origen: 'manual', fijo: fijar[c.campo] } : c,
    );
    const screen = await abrir({ ...SPECS_4874, campos }, /Specs técnicas/);
    await expect.element(screen.getByText('Fijo · María Fernanda Etcheverry, 30/12/2026')).toBeVisible();
    await expect.element(screen.getByText('Fijo · a mano').first()).toBeVisible();
    await expect.element(screen.getByRole('button', { name: 'Soltar Pantalla Tipo de panel' })).toBeVisible();
    await expect.element(screen.getByRole('button', { name: 'Fijar Pantalla Tamaño' })).toBeVisible();
    sinScrollHorizontal();
    await shot('fijar');
  });

  it('shows the variants of a base, with the ones to load by hand', async () => {
    const screen = await abrir(SPECS_BASE, 'Variantes 5');
    await expect.element(screen.getByText('No se entiende «OB»')).toBeVisible();
    sinScrollHorizontal();
    await shot('variantes');
  });

  it('filters the bases, each with how many variants it has', async () => {
    await page.viewport(width, height);
    setTheme(theme);
    document.body.style.background = 'var(--cf-bg-app)';
    const bases = LISTA.filter((p) => p.variantes);
    productoMaestroAPI.listar.mockImplementation(({ familia, limit }) =>
      Promise.resolve({ data: { total: familia ? bases.length : LISTA.length, items: limit === 1 ? [] : familia ? bases : LISTA } }),
    );
    const screen = await render(<AbmProductos />);
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Bases y variantes' }), 'Solo bases');
    await expect.element(screen.getByText('Base de 4 variantes, 3 no la siguen')).toBeVisible();
    await expect.element(screen.getByText('2 de 2 · ordenado por stock')).toBeVisible();
    sinScrollHorizontal();
    await shot('filtro-bases');
  });

  it('shows what following the base would change before confirming it', async () => {
    productoSpecsAPI.previaHerencia.mockImplementation((_base, ids) =>
      Promise.resolve({ data: { ...PREVIA_HERENCIA, variantes: PREVIA_HERENCIA.variantes.filter((v) => ids.includes(v.item_id)) } }),
    );
    productoSpecsAPI.historialHerencia.mockResolvedValue({ data: HISTORIAL_HERENCIA });
    const screen = await abrir(SPECS_BASE_SUELTAS, 'Variantes 4');
    await expect.element(screen.getByText(/No se entiende «OB»: perdería/)).toBeVisible();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Todas siguen a la base' }));
    await expect.element(screen.getByRole('button', { name: 'Confirmar 2 variantes' })).toBeEnabled();
    sinScrollHorizontal();
    await shot('herencia');
  });

  it('shows what saving a base corrects in its variants', async () => {
    const screen = await abrir(SPECS_BASE, 'Specs técnicas 9 / 17');
    await userEvent.fill(screen.getByLabelText('Procesador Modelo', { exact: true }), '7535HS');
    await userEvent.fill(screen.getByLabelText('Memoria Capacidad', { exact: true }), '16');
    await expect.element(screen.getByRole('region', { name: 'Cambios en las variantes' })).toBeVisible();
    sinScrollHorizontal();
    await shot('base');
  });

  it('shows the photo with its marked screen and the image of each product', async () => {
    productoImagenesAPI.leer.mockResolvedValue({ data: IMAGENES });
    productoImagenesAPI.foto.mockResolvedValue({ data: notebook('black') });
    productoImagenesAPI.imagen.mockImplementation((_base, id) => Promise.resolve({ data: notebook(id % 2 ? 'steelblue' : 'black', 1200) }));
    const screen = await abrir(SPECS_BASE, 'Imágenes');
    await expect.element(screen.getByAltText('Foto de la base')).toBeVisible();
    await expect.element(screen.getByText('No se entiende «OB». Faltan RAM, disco y sistema')).toBeVisible();
    await expect.poll(() => document.querySelectorAll('img[alt^="Imagen de"]').length).toBe(IMAGENES.listas);
    const foto = document.querySelector('img[alt="Foto de la base"]').getBoundingClientRect();
    const puntos = document.querySelector('svg[viewBox="0 0 1200 1000"]').getBoundingClientRect();
    expect(Math.abs(foto.height - puntos.height)).toBeLessThan(1);
    sinScrollHorizontal();
    await shot('imagenes');
  });

  it('shows a variant with the data of its base', async () => {
    const screen = await abrir(SPECS_VARIANTE, 'Specs técnicas 9 / 17');
    await expect.element(screen.getByRole('button', { name: 'Abrir la base' })).toBeVisible();
    sinScrollHorizontal();
    await shot('variante');
  });
});
