/**
 * "Filas finas" in Tienda's new view (tienda-a-pubml S8 + L7): compact rows showing each price, its markup and its
 * "c/ SO" value visibly when the product has sell out; c/IVA, the Rebate block, Out of Cards / En cards, "(+x%)" and
 * campaign caps go into its tooltip. Inline edits still open and save.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, act, within, fireEvent } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import Tienda from './Tienda';
import api, { productosAPI } from '../services/api';

vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: vi.fn() }));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], rol: null, cargandoPermisos: false, tienePermiso: () => true }),
  PermisosProvider: ({ children }) => children,
}));

const PRODUCTO = {
  item_id: 1,
  codigo: 'SKU-FINA',
  descripcion: 'Notebook con una descripción bastante larga para una sola línea',
  marca: 'BRAND_X',
  stock: 5,
  moneda_costo: 'USD',
  costo: 10,
  precio_lista_ml: 90000,
  markup: 10,
  participa_rebate: true,
  precio_rebate: 85000,
  markup_rebate: 4,
  out_of_cards: false,
  precio_sugerido_sin_iva: 13845,
  precio_sugerido_con_iva: 16752.45,
  markup_sugerido_total: 30,
  markup_sugerido_valor: 5,
  precio_gremio_sin_iva: 12780,
  precio_gremio_con_iva: 15463.8,
  markup_gremio: 20,
  participa_web_transferencia: true,
  porcentaje_markup_web: 6,
  precio_web_transferencia: 16000,
  markup_web_real: 21.5,
  precio_3_cuotas: 99000,
  markup_3_cuotas: 1,
  precio_6_cuotas: 104000,
  markup_6_cuotas: 2,
  precio_9_cuotas: 110000,
  markup_9_cuotas: 3,
  precio_12_cuotas: 120000,
  markup_12_cuotas: 4,
  sell_in_out: {
    sell_out: Object.fromEntries(
      ['clasica', 'rebate', 'sugerido', 'gremio', 'web_transf', 'cuota_clasica_3', 'cuota_clasica_6', 'cuota_clasica_9', 'cuota_clasica_12'].map((k) => [
        k,
        { monto_unit: 500, campana_ids: [243], topes: [{ campana_id: 243, tope_unidades: 70, vendidas: 64 }] },
      ]),
    ),
    markups_sell_in: {},
    markups_sell_in_out: {
      clasica: 12,
      rebate: 6,
      sugerido: 50,
      gremio: 38.89,
      web_transf: 26.5,
      cuota_clasica_3: 11.2,
      cuota_clasica_6: 12.3,
      cuota_clasica_9: 13.4,
      cuota_clasica_12: 14.5,
    },
  },
};

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('tienda.vistaNueva', '1');
  localStorage.setItem('tienda.densidad', 'true');
  productosAPI.listarTienda.mockReset();
  productosAPI.listarTienda.mockResolvedValue({ data: { productos: [PRODUCTO], total: 1 } });
  productosAPI.statsDinamicos.mockResolvedValue({ data: {} });
  productosAPI.marcas.mockResolvedValue({ data: { marcas: [] } });
  productosAPI.subcategorias.mockResolvedValue({ data: { categorias: [] } });
  api.get.mockImplementation((url) => {
    if (url === '/tipo-cambio/actual') return Promise.resolve({ data: { compra: 1000, venta: 1000 } });
    if (url.startsWith('/auditoria') || url.startsWith('/usuarios/pms')) return Promise.resolve({ data: [] });
    return Promise.resolve({ data: {} });
  });
  api.patch.mockReset();
  api.patch.mockResolvedValue({ data: {} });
  api.post.mockReset();
  api.post.mockResolvedValue({ data: {} });
});

async function renderTienda() {
  await act(async () => {
    renderWithRouter(<Tienda />);
  });
  await waitFor(() => expect(screen.getByText(PRODUCTO.descripcion)).toBeInTheDocument());
}

const tabla = () => screen.getByRole('table', { name: 'Productos de Tienda' });
const fila = () => within(tabla()).getByText(PRODUCTO.descripcion).closest('tr');
const celda = (key) => fila().querySelector(`td[data-column="${key}"]`);
const tooltip = (key) => celda(key).querySelector('[title]')?.getAttribute('title') ?? '';

async function mostrarCuota3() {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: /Columnas/ }));
  });
  const picker = within(screen.getByRole('group', { name: 'Elegir columnas visibles' }));
  await act(async () => {
    fireEvent.click(picker.getByRole('checkbox', { name: '3 Cuotas' }));
  });
}

describe('Tienda "Filas finas": compact rows with visible c/ SO', () => {
  it('Precio Clásica shows price, markup, Clásica c/ SO and Rebate c/ SO visibly; Rebate price, cards badge and caps go to its tooltip', async () => {
    await renderTienda();

    expect(celda('precio_clasica')).toHaveTextContent('$90.000');
    expect(celda('precio_clasica')).toHaveTextContent('10.00%');
    expect(celda('precio_clasica')).toHaveTextContent('c/ SO: 12,00 %');
    expect(celda('precio_clasica')).toHaveTextContent('Reb c/ SO: 6,00 %');
    expect(celda('precio_clasica')).not.toHaveTextContent('Rebate');
    expect(celda('precio_clasica')).not.toHaveTextContent('En cards');
    expect(celda('precio_clasica').querySelector('.clasica-rebate-resumen')).toBeNull();

    expect(tooltip('precio_clasica').split('\n')).toEqual([
      'Rebate: $85.000,00 · 4.00%',
      'En cards',
      'c/ SO: 12,00 %',
      'vendidas 64 / tope 70',
      'Reb c/ SO: 6,00 %',
      'vendidas 64 / tope 70',
    ]);
    const soEls = [...celda('precio_clasica').querySelectorAll('.tienda-celda-fina__so')];
    expect(soEls.map((el) => el.textContent)).toEqual(['c/ SO: 12,00 %', 'Reb c/ SO: 6,00 %']);
    expect(soEls[0].getAttribute('title')).toContain('Campañas: #243');
    expect(soEls[0].getAttribute('title')).toContain('vendidas 64 / tope 70');
    expect(soEls[1].getAttribute('title')).toContain('Campañas: #243');
  });

  it('Sugerido, Gremio, Web Transf. and Cuotas show c/ SO visibly while keeping c/IVA and "(+x%)" in the tooltip', async () => {
    await renderTienda();
    await mostrarCuota3();

    expect(celda('precio_sugerido')).toHaveTextContent('$ 13.845,00');
    expect(celda('precio_sugerido')).toHaveTextContent('30.0%');
    expect(celda('precio_sugerido')).toHaveTextContent('c/ SO: 50,00 %');
    expect(celda('precio_sugerido')).not.toHaveTextContent('c/IVA');
    expect(celda('precio_sugerido')).not.toHaveTextContent('(+5%)');
    expect(tooltip('precio_sugerido')).toContain('$ 16.752,45 c/IVA');
    expect(tooltip('precio_sugerido')).toContain('Markup sugerido: +5%');
    expect(tooltip('precio_sugerido')).toContain('c/ SO: 50,00 %');

    expect(celda('precio_gremio')).toHaveTextContent('$ 12.780,00');
    expect(celda('precio_gremio')).toHaveTextContent('c/ SO: 38,89 %');
    expect(celda('precio_gremio')).not.toHaveTextContent('c/IVA');
    expect(tooltip('precio_gremio')).toContain('$ 15.463,80 c/IVA');
    expect(tooltip('precio_gremio')).toContain('c/ SO: 38,89 %');

    expect(celda('web_transf')).toHaveTextContent('$16.000');
    expect(celda('web_transf')).toHaveTextContent('21.50%');
    expect(celda('web_transf')).toHaveTextContent('c/ SO: 26,50 %');
    expect(celda('web_transf')).not.toHaveTextContent('(+6%)');
    expect(tooltip('web_transf')).toContain('(+6%)');
    expect(tooltip('web_transf')).toContain('c/ SO: 26,50 %');

    expect(celda('precio_3_cuotas')).toHaveTextContent('$99.000');
    expect(celda('precio_3_cuotas')).toHaveTextContent('1.00%');
    expect(celda('precio_3_cuotas')).toHaveTextContent('c/ SO: 11,20 %');
  });

  it('shows "c/ SO: pendiente" when monto_unit is null, omits c/ SO without cost/markup, and renders no S.O line without campaigns', async () => {
    productosAPI.listarTienda.mockResolvedValue({
      data: {
        productos: [
          {
            ...PRODUCTO,
            item_id: 2,
            descripcion: 'Pendiente y sin costo',
            costo: null,
            markup: null,
            sell_in_out: {
              sell_out: {
                clasica: { monto_unit: 500, campana_ids: [3] },
                sugerido: { monto_unit: null, campana_ids: [4] },
              },
              markups_sell_in: {},
              markups_sell_in_out: {},
            },
          },
          { ...PRODUCTO, item_id: 3, descripcion: 'Sin campanas', sell_in_out: null },
        ],
        total: 2,
      },
    });
    await act(async () => {
      renderWithRouter(<Tienda />);
    });
    await waitFor(() => expect(screen.getByText('Pendiente y sin costo')).toBeInTheDocument());

    const filaPendiente = within(tabla()).getByText('Pendiente y sin costo').closest('tr');
    const c = (tr, key) => tr.querySelector(`td[data-column="${key}"]`);
    // clasica has monto_unit but no markup (cost missing): never coalesce cost to 0 -> no c/ SO line.
    expect(c(filaPendiente, 'precio_clasica')).not.toHaveTextContent('c/ SO');
    expect(c(filaPendiente, 'precio_clasica').querySelector('.tienda-celda-fina__so')).toBeNull();
    // sugerido has null monto_unit (missing FX/base): shows pendiente.
    expect(c(filaPendiente, 'precio_sugerido')).toHaveTextContent('c/ SO: pendiente');

    const filaSin = within(tabla()).getByText('Sin campanas').closest('tr');
    expect(filaSin.querySelector('.tienda-celda-fina__so')).toBeNull();
  });

  it('stacks no second line in any product or price cell, and the description is one line with its full text as tooltip', async () => {
    await renderTienda();

    for (const key of ['descripcion', 'precio_clasica', 'precio_sugerido', 'precio_gremio', 'web_transf', 'web_tarjeta']) {
      expect(celda(key).querySelector('div')).toBeNull();
    }
    const descripcion = celda('descripcion').querySelector('.tienda-celda-fina');
    expect(descripcion).toHaveAttribute('title', PRODUCTO.descripcion);
  });

  it('a click on the Sugerido value still opens its markup editor and saves through the same endpoint', async () => {
    await renderTienda();

    await act(async () => {
      fireEvent.click(within(celda('precio_sugerido')).getByText('$ 13.845,00', { exact: false }));
    });
    const input = celda('precio_sugerido').querySelector('.markup-sugerido-edit-input');
    expect(input).not.toBeNull();
    fireEvent.change(input, { target: { value: '7' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });

    expect(api.patch).toHaveBeenCalledWith('/markups-tienda/productos/1/markup-sugerido', { markup_sugerido: 7 });
  });

  it('a click on an instalment price still opens its editor and saves through the same endpoint', async () => {
    await renderTienda();
    await mostrarCuota3();
    expect(celda('precio_3_cuotas').querySelector('div')).toBeNull();

    await act(async () => {
      fireEvent.click(within(celda('precio_3_cuotas')).getByText('$99.000', { exact: false }));
    });
    const input = celda('precio_3_cuotas').querySelector('input');
    fireEvent.change(input, { target: { value: '98000' } });
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });

    expect(api.post).toHaveBeenCalledWith('/precios/set-cuota', null, {
      params: { item_id: 1, tipo_cuota: '3', precio: 98000 },
    });
  });

  it('normal rows still stack every line', async () => {
    localStorage.setItem('tienda.densidad', 'false');
    await renderTienda();

    expect(celda('precio_clasica')).toHaveTextContent('c/ SO: 12,00 %');
    expect(celda('precio_clasica').querySelector('.clasica-rebate-resumen')).not.toBeNull();
    expect(celda('precio_clasica')).toHaveTextContent('En cards');
    expect(celda('precio_sugerido')).toHaveTextContent('c/IVA');
    expect(celda('web_transf')).toHaveTextContent('(+6%)');
  });
});
