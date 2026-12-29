/**
 * TacticalNuevo — the "Nuevo tactical" screen (tactical T2), built from the owner-approved OpenDesign screens
 * handoffs/diseno-tactical/nuevo-tactical-aprobado.html (sell out) and nuevo-tactical-sell-in-aprobado.html (sell in).
 * It posts the tactical and all its lines at once to `POST /tacticals` (handoffs/tactical-tarea.md, API contract).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import TacticalNuevo from './TacticalNuevo';
import api, { productosAPI } from '../services/api';
import { CATALOGO, OPERACIONES } from '../components/tactical/tacticalFixtures';
import { TACTICAL_BPS, TACTICAL_REBATE } from '../components/tacticals/tacticalsFixtures';

const mockTienePermiso = vi.fn();
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: (codigo) => mockTienePermiso(codigo), cargandoPermisos: false }),
  PermisosProvider: ({ children }) => children,
}));

/** The list Nuevo tactical goes back to, with the query it lands on (the Tacticals tab). */
function Listado() {
  const { search, state } = useLocation();
  return (
    <>
      <p>{`Listado de sell in${search}`}</p>
      {state?.aviso && <p>{state.aviso}</p>}
    </>
  );
}

function renderAt(url) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/sell-in/tactical/nuevo" element={<TacticalNuevo />} />
        <Route path="/sell-in" element={<Listado />} />
      </Routes>
    </MemoryRouter>,
  );
}

/** `renderAt`, then let the page's own reads (brands, categories, stores) settle, for a test that asserts only what
 * the first render shows. */
async function renderCargado(url) {
  const resultado = renderAt(url);
  await act(async () => {});
  return resultado;
}

const linea = (n) => screen.getByRole('group', { name: `Línea ${n}` });
const crear = () => screen.getAllByRole('button', { name: 'Crear tactical' })[0];

async function fillHeader(user, { nombre = 'Tacticals BPS Noviembre Q1FY27', marca = 'HP' } = {}) {
  await user.type(screen.getByLabelText('Nombre'), nombre);
  await screen.findByRole('option', { name: marca });
  await user.selectOptions(screen.getByLabelText('Marca'), marca);
  await user.type(screen.getByLabelText('Desde'), '2026-11-01');
  await user.type(screen.getByLabelText('Hasta'), '2026-11-30');
}

async function pickProducts(user, n, query, descripciones) {
  await user.click(within(linea(n)).getByRole('button', { name: '+ Producto' }));
  const picker = screen.getByRole('dialog', { name: 'Agregar productos a la línea' });
  await user.type(within(picker).getByLabelText('Buscar productos'), query);
  for (const descripcion of descripciones) {
    await user.click(await within(picker).findByRole('checkbox', { name: new RegExp(descripcion) }));
  }
  await user.click(within(picker).getByRole('button', { name: 'Agregar a la línea' }));
}

beforeEach(() => {
  vi.clearAllMocks();
  mockTienePermiso.mockReturnValue(true);
  productosAPI.marcas.mockResolvedValue({ data: { marcas: ['HP', 'TP-Link'] } });
  productosAPI.categorias.mockResolvedValue({ data: { categorias: ['Monitores', 'Notebooks', 'Redes'] } });
  api.get.mockImplementation((url, config) => {
    if (url === '/buscar-productos-catalogo') {
      const words = config.params.q.toLowerCase().split(/\s+/);
      const hits = CATALOGO.filter((p) => words.every((w) => `${p.codigo} ${p.descripcion}`.toLowerCase().includes(w)));
      return Promise.resolve({ data: hits });
    }
    if (url === '/sell-in/compras/operaciones') return Promise.resolve({ data: { items: OPERACIONES } });
    return Promise.resolve({ data: {} });
  });
  api.post.mockResolvedValue({ data: { id: 7 } });
});

describe('the header', () => {
  it('opens on sell out from the Sell out tab, in USD with the exchange-rate mode, and offers no invoice scope', async () => {
    await renderCargado('/sell-in/tactical/nuevo?tipo=sell_out');
    expect(screen.getByRole('heading', { name: 'Nuevo tactical' })).toBeInTheDocument();
    expect(
      screen.getByText('La marca te paga por cada unidad vendida en el rango. Cargá el tactical y sus líneas en un solo paso.'),
    ).toBeInTheDocument();
    const tipo = screen.getByRole('group', { name: 'Tipo' });
    expect(within(tipo).getByRole('button', { name: 'Sell out' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(screen.getByRole('group', { name: 'Moneda' })).getByRole('button', { name: 'USD' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByLabelText('Tipo de cambio')).toBeInTheDocument();
    expect(screen.getByLabelText('Se acumula con otras campañas')).toBeChecked();
    expect(screen.getByLabelText('Los montos incluyen IVA')).not.toBeChecked();
    expect(within(linea(1)).queryByRole('button', { name: 'Factura' })).not.toBeInTheDocument();
    expect(within(linea(1)).getByRole('button', { name: 'monto total' })).toBeEnabled();
  });

  it('opens on sell in from the Sell in tab, in ARS without the exchange rate, with the invoice scope and total amount', async () => {
    await renderCargado('/sell-in/tactical/nuevo?tipo=sell_in');
    expect(
      screen.getByText('Baja el costo de lo que vendés en el rango. Cargá el tactical y sus líneas en un solo paso.'),
    ).toBeInTheDocument();
    expect(within(screen.getByRole('group', { name: 'Moneda' })).getByRole('button', { name: 'ARS' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.queryByLabelText('Tipo de cambio')).not.toBeInTheDocument();
    expect(within(linea(1)).getByRole('button', { name: 'Factura' })).toBeInTheDocument();
    // A new total amount over products, a brand or a category is not offered (T5 PR A, L25); an invoice line is one.
    expect(within(linea(1)).queryByRole('button', { name: 'monto total' })).not.toBeInTheDocument();
  });

  it('on sell in in USD offers no new total amount over products, whatever the exchange rate (T5 PR A)', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in');
    await user.click(within(screen.getByRole('group', { name: 'Moneda' })).getByRole('button', { name: 'USD' }));
    await user.click(within(linea(1)).getByRole('button', { name: 'Productos' }));
    expect(within(linea(1)).queryByRole('button', { name: 'monto total' })).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Tipo de cambio'), 'fijo');
    expect(within(linea(1)).queryByRole('button', { name: 'monto total' })).not.toBeInTheDocument();
  });

  it('offers only the type the user can manage', async () => {
    mockTienePermiso.mockImplementation((codigo) => codigo !== 'sell_out.gestionar');
    await renderCargado('/sell-in/tactical/nuevo?tipo=sell_out');
    const tipo = screen.getByRole('group', { name: 'Tipo' });
    expect(within(tipo).getByRole('button', { name: 'Sell in' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(tipo).getByRole('button', { name: 'Sell out' })).toBeDisabled();
  });

  it('without sell_in.gestionar nor sell_out.gestionar it says so and offers nothing to create', async () => {
    mockTienePermiso.mockImplementation((codigo) => !codigo.endsWith('.gestionar'));
    await renderCargado('/sell-in/tactical/nuevo?tipo=sell_in');
    expect(screen.getByText('No tenés permiso para crear tacticals.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Crear tactical' })).not.toBeInTheDocument();
  });
});

describe('creating a tactical', () => {
  it('posts a sell out tactical with one product per line, its amount per unit and its unit cap', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');
    await fillHeader(user);
    await user.type(screen.getByLabelText('Referencia de la marca'), 'Q1 FY27 · BPS');
    await pickProducts(user, 1, 'aio hp g2', ['AIO HP G2 R5 16G 512 W11H']);
    await user.type(within(linea(1)).getByLabelText('Monto de la línea 1'), '220');
    await user.type(within(linea(1)).getByLabelText('Tope de unidades, línea 1'), '90');
    expect(within(linea(1)).getByText('USD 19.800')).toBeInTheDocument();

    await user.click(crear());
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/tacticals', {
        tipo: 'sell_out',
        nombre: 'Tacticals BPS Noviembre Q1FY27',
        marcas: ['HP'],
        referencia: 'Q1 FY27 · BPS',
        fecha_desde: '2026-11-01',
        fecha_hasta: '2026-11-30',
        moneda: 'USD',
        tc_modo: 'al_cobro',
        incluye_iva: false,
        acumulable: true,
        nota: null,
        // A new tactical starts with every sale (ML, outside sales, Tienda Nube), one shared cap; "all" is the flag,
        // with no channel row (S2).
        todas_tiendas: true,
        tope_compartido: true,
        tiendas: [],
        lineas: [
          {
            alcance: 'productos',
            item_ids: [101],
            modo_monto: 'por_unidad',
            valor: 220,
            tope_unidades: 90,
            tope_monto: null,
            tope_por_producto: true,
          },
        ],
      }),
    );
    expect(await screen.findByText('Listado de sell in?tab=tacticals')).toBeInTheDocument();
  });

  it('posts a sell out total amount split among the line\'s products by the chosen criterion (S1)', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');
    await fillHeader(user);
    await pickProducts(user, 1, 'notebook hp', ['Notebook HP 250RG10', 'Notebook HP 255r G10']);
    await user.click(within(linea(1)).getByRole('button', { name: 'monto total' }));
    await user.type(within(linea(1)).getByLabelText('Monto de la línea 1'), '1200');

    await user.click(crear());
    expect(await screen.findByText('Hay 1 línea sin reparto del monto total. Completala o eliminala.')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();

    await user.selectOptions(within(linea(1)).getByLabelText('Reparto del monto total, línea 1'), 'costo');
    await user.click(crear());
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1].lineas).toEqual([
      {
        alcance: 'productos',
        item_ids: [103, 104],
        modo_monto: 'monto_total',
        valor: 1200,
        tope_unidades: null,
        tope_monto: null,
        reparto_criterio: 'costo',
      },
    ]);
  });

  it('shares the caps of a line with several products only when asked, and says what it can charge at most', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');
    await fillHeader(user);
    await pickProducts(user, 1, 'monitor hp', ['Monitor HP V24i G5', 'Monitor HP V27i G5', 'Monitor HP P24 G5']);
    expect(within(linea(1)).getAllByRole('button', { name: /^Quitar Monitor/ })).toHaveLength(3);
    await user.type(within(linea(1)).getByLabelText('Monto de la línea 1'), '12');
    await user.type(within(linea(1)).getByLabelText('Tope de unidades, línea 1'), '300');
    // Per product: each of the three products has its own 300-unit cap.
    expect(within(linea(1)).getByText('USD 10.800')).toBeInTheDocument();
    await user.click(within(linea(1)).getByRole('button', { name: 'Por producto' }));
    expect(within(linea(1)).getByRole('button', { name: 'Compartido' })).toBeInTheDocument();
    await user.type(within(linea(1)).getByLabelText('Tope de monto en USD, línea 1'), '3000');
    expect(within(linea(1)).getByText('USD 3.000')).toBeInTheDocument();

    await user.click(crear());
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1].lineas).toEqual([
      {
        alcance: 'productos',
        item_ids: [201, 202, 203],
        modo_monto: 'por_unidad',
        valor: 12,
        tope_unidades: 300,
        tope_monto: 3000,
        tope_por_producto: false,
      },
    ]);
  });

  it('posts a sell in tactical with a brand line, a category line and a line per chosen invoice', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in');
    await fillHeader(user, { nombre: 'Rebate TP-Link noviembre', marca: 'TP-Link' });

    await user.click(within(linea(1)).getByRole('button', { name: 'Marca' }));
    await user.selectOptions(within(linea(1)).getByLabelText('Marca de la línea'), 'TP-Link');
    expect(within(linea(1)).getByText('Aplica a todos los productos de la marca.')).toBeInTheDocument();
    await user.click(within(linea(1)).getByRole('button', { name: '%' }));
    await user.type(within(linea(1)).getByLabelText('Monto de la línea 1'), '3,6');

    await user.click(screen.getByRole('button', { name: '+ Agregar línea' }));
    await user.keyboard('{Escape}');
    await user.click(within(linea(2)).getByRole('button', { name: 'Categoría' }));
    await user.selectOptions(within(linea(2)).getByLabelText('Categoría de la línea'), 'Redes');
    await user.click(within(linea(2)).getByRole('button', { name: '%' }));
    await user.type(within(linea(2)).getByLabelText('Monto de la línea 2'), '1,5');

    await user.click(screen.getByRole('button', { name: '+ Agregar línea' }));
    await user.keyboard('{Escape}');
    await user.click(within(linea(3)).getByRole('button', { name: 'Factura' }));
    expect(within(linea(3)).getByRole('button', { name: 'monto total' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(within(linea(3)).getByRole('button', { name: '+ Factura' }));
    const picker = screen.getByRole('dialog', { name: 'Agregar facturas a la línea' });
    expect(within(picker).getByText('El monto se reparte entre los productos de la factura según lo facturado.')).toBeInTheDocument();
    await user.type(within(picker).getByLabelText('Buscar facturas'), '0003');
    await user.click(await within(picker).findByRole('checkbox', { name: /FC A 0003-00012345/ }));
    await user.click(within(picker).getByRole('checkbox', { name: /FC A 0003-00012346/ }));
    await user.click(within(picker).getByRole('button', { name: 'Agregar a la línea' }));
    expect(within(linea(3)).getAllByRole('button', { name: /^Quitar FC A/ })).toHaveLength(2);
    await user.type(within(linea(3)).getByLabelText('Monto de la línea 3'), '850000');

    await user.click(crear());
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    const body = api.post.mock.calls[0][1];
    expect(body).toEqual(expect.objectContaining({ tipo: 'sell_in', moneda: 'ARS', marcas: ['TP-Link'] }));
    // S5, owner 2026-11-10: "lo de tiendas no aplica a sell in, es solo para sell out": no store picker, no scope sent
    // (the server keeps today's reach: every sale, one cap).
    expect(screen.queryByText('Tiendas donde aplica')).not.toBeInTheDocument();
    expect(body).not.toHaveProperty('todas_tiendas');
    expect(body).not.toHaveProperty('tope_compartido');
    expect(body).not.toHaveProperty('tiendas');
    // ARS sends no exchange-rate fields (Contrato final).
    expect(body).not.toHaveProperty('tc_modo');
    expect(body).not.toHaveProperty('tipo_cambio');
    const factura = (id) => ({
      alcance: 'factura',
      pedido_compra_id: id,
      modo_monto: 'monto_total',
      valor: 850000,
      tope_unidades: null,
      tope_monto: null,
    });
    expect(body.lineas).toEqual([
      {
        alcance: 'marca',
        marca: 'TP-Link',
        modo_monto: 'porcentaje',
        valor: 3.6,
        tope_unidades: null,
        tope_monto: null,
      },
      {
        alcance: 'categoria',
        categoria: 'Redes',
        modo_monto: 'porcentaje',
        valor: 1.5,
        tope_unidades: null,
        tope_monto: null,
      },
      factura(9001),
      factura(9002),
    ]);
  });

  it('copies and deletes a line', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');
    await pickProducts(user, 1, 'aio hp g2', ['AIO HP G2 R5 16G 512 W11H']);
    await user.type(within(linea(1)).getByLabelText('Monto de la línea 1'), '220');
    await user.click(within(linea(1)).getByRole('button', { name: 'Duplicar línea 1' }));
    expect(within(linea(2)).getByLabelText('Monto de la línea 2')).toHaveValue('220');
    expect(within(linea(2)).getByRole('button', { name: /^Quitar AIO HP G2/ })).toBeInTheDocument();
    await user.click(within(linea(1)).getByRole('button', { name: 'Eliminar línea 1' }));
    expect(screen.queryByRole('group', { name: 'Línea 2' })).not.toBeInTheDocument();
  });
});

describe('what stops a save', () => {
  it('asks for a name before anything else', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');
    await user.click(crear());
    expect(await screen.findByText('Poné un nombre para el tactical antes de crearlo.')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('names the lines left without products', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');
    await fillHeader(user);
    await user.click(crear());
    expect(await screen.findByText('Hay 1 línea sin productos. Completala o eliminala.')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('shows the backend message naming the line the user sees, even when invoices split it', async () => {
    api.post.mockRejectedValue({
      response: { status: 422, data: { error: { message: 'Línea 2: la factura 9002 ya tiene un sell in con ese tactical.' } } },
    });
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in');
    await fillHeader(user, { nombre: 'Rebate', marca: 'TP-Link' });
    await user.click(within(linea(1)).getByRole('button', { name: 'Factura' }));
    await user.click(within(linea(1)).getByRole('button', { name: '+ Factura' }));
    const picker = screen.getByRole('dialog', { name: 'Agregar facturas a la línea' });
    await user.type(within(picker).getByLabelText('Buscar facturas'), '0003');
    await user.click(await within(picker).findByRole('checkbox', { name: /FC A 0003-00012345/ }));
    await user.click(within(picker).getByRole('checkbox', { name: /FC A 0003-00012346/ }));
    await user.click(within(picker).getByRole('button', { name: 'Agregar a la línea' }));
    await user.type(within(linea(1)).getByLabelText('Monto de la línea 1'), '1000');
    await user.click(screen.getByRole('button', { name: '+ Agregar línea' }));
    await user.keyboard('{Escape}');
    await pickProducts(user, 2, 'router', ['Router TP-Link Archer AX55']);
    await user.type(within(linea(2)).getByLabelText('Monto de la línea 2'), '5');

    await user.click(crear());
    // The backend's line 2 is the second invoice of the screen's line 1.
    expect(await screen.findByRole('alert')).toHaveTextContent('Línea 1: la factura 9002 ya tiene un sell in con ese tactical.');
    expect(screen.queryByText(/Listado de sell in/)).not.toBeInTheDocument();
  });
});

describe('an all-invoice sell in (factura sin fecha S2c)', () => {
  it('asks no dates, says Por factura and sends none', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in');
    await user.type(screen.getByLabelText('Nombre'), 'Rebate factura');
    await screen.findByRole('option', { name: 'TP-Link' });
    await user.selectOptions(screen.getByLabelText('Marca'), 'TP-Link');
    expect(screen.getByLabelText('Desde')).toBeInTheDocument();
    await user.click(within(linea(1)).getByRole('button', { name: 'Factura' }));
    await user.click(within(linea(1)).getByRole('button', { name: '+ Factura' }));
    const picker = screen.getByRole('dialog', { name: 'Agregar facturas a la línea' });
    await user.type(within(picker).getByLabelText('Buscar facturas'), '0003');
    await user.click(await within(picker).findByRole('checkbox', { name: /FC A 0003-00012345/ }));
    await user.click(within(picker).getByRole('button', { name: 'Agregar a la línea' }));
    await user.type(within(linea(1)).getByLabelText('Monto de la línea 1'), '1000');

    expect(screen.queryByLabelText('Desde')).not.toBeInTheDocument();
    expect(screen.getByTestId('tactical-stickybar')).toHaveTextContent('Por factura');
    await user.click(crear());

    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1]).toMatchObject({ fecha_desde: null, fecha_hasta: null });
    expect(await screen.findByText('Listado de sell in?tab=tacticals')).toBeInTheDocument();
  });
});

describe('a per-unit invoice line with products left without an amount (owner 2026-12-29)', () => {
  const item = (item_id, codigo) => ({ item_id, codigo, descripcion: codigo, categoria: 'Redes', cantidad: 10, precio_unit: '10', neto: '100', moneda: 'ARS' });
  const FACTURADO = { facturado: true, moneda: 'ARS', tipo_cambio: null, tasa_bna: null, items: [item(1, 'AX23'), item(2, 'AX53')] };

  const guardada = (valor, items) => ({
    ...TACTICAL_REBATE,
    lineas: [
      { ...TACTICAL_REBATE.lineas[0], alcance: 'factura', marca: null, modo_monto: 'por_unidad', valor, pedido_compra_id: 9002, pedido_numero: 'OC 12346', grupos: [], items },
    ],
  });
  const conFacturado = (detalle) => {
    const antes = api.get.getMockImplementation();
    api.get.mockImplementation((url, ...resto) => {
      if (url.endsWith('/facturado')) return Promise.resolve({ data: FACTURADO });
      if (url === '/tacticals/1') return Promise.resolve({ data: detalle });
      return antes(url, ...resto);
    });
  };

  it('names them before creating, and the user may go back or go on', async () => {
    const user = userEvent.setup();
    conFacturado();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in');
    await user.type(screen.getByLabelText('Nombre'), 'Rebate factura');
    await screen.findByRole('option', { name: 'TP-Link' });
    await user.selectOptions(screen.getByLabelText('Marca'), 'TP-Link');
    await user.click(within(linea(1)).getByRole('button', { name: 'Factura' }));
    await user.click(within(linea(1)).getByRole('button', { name: '+ Factura' }));
    const picker = screen.getByRole('dialog', { name: 'Agregar facturas a la línea' });
    await user.type(within(picker).getByLabelText('Buscar facturas'), '0003');
    await user.click(await within(picker).findByRole('checkbox', { name: /FC A 0003-00012345/ }));
    await user.click(within(picker).getByRole('button', { name: 'Agregar a la línea' }));
    await user.click(within(linea(1)).getByRole('button', { name: 'por unidad' }));
    await screen.findByLabelText('Monto por unidad de AX23');

    await user.click(crear());
    expect(screen.getByRole('alert')).toHaveTextContent('Hay 1 línea sin ningún producto con monto. Completala o eliminala.');

    await user.type(screen.getByLabelText('Monto por unidad de AX23'), '5');
    await user.click(crear());
    let dialogo = screen.getByRole('dialog', { name: 'Hay productos sin monto' });
    expect(dialogo).toHaveTextContent('Este producto quedó sin monto y no recibe descuento: AX53.');
    await user.click(within(dialogo).getByRole('button', { name: 'Seguir editando' }));
    expect(api.post).not.toHaveBeenCalled();

    await user.click(crear());
    dialogo = screen.getByRole('dialog', { name: 'Hay productos sin monto' });
    await user.click(within(dialogo).getByRole('button', { name: 'Crear igual' }));

    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(api.post.mock.calls[0][1].lineas).toEqual([
      expect.objectContaining({ modo_monto: 'por_unidad', valor: null, items: [{ item_id: 1, monto_unit: 5 }, { item_id: 2 }] }),
    ]);
  });

  it('an edit names them in its confirmation', async () => {
    const user = userEvent.setup();
    conFacturado(guardada(null, [{ item_id: 1, codigo: 'AX23', monto_unit: '5.00' }, { item_id: 2, codigo: 'AX53' }]));
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in&editar=1');
    await screen.findByDisplayValue(TACTICAL_REBATE.nombre);

    await user.click(screen.getAllByRole('button', { name: 'Guardar cambios' })[0]);

    expect(screen.getByRole('dialog', { name: '¿Guardar los cambios?' })).toHaveTextContent('no recibe descuento: AX53.');
  });

  it('names a product of a later invoice nobody loaded yet, also when it is the only empty one', async () => {
    const user = userEvent.setup();
    conFacturado(guardada(null, [{ item_id: 1, codigo: 'AX23', monto_unit: '5.00' }]));
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in&editar=1');
    await screen.findByText('Ítem nuevo sin cargar');

    await user.click(screen.getAllByRole('button', { name: 'Guardar cambios' })[0]);
    expect(screen.getByRole('dialog', { name: '¿Guardar los cambios?' })).toHaveTextContent('no recibe descuento: AX53.');
  });

  it('a stored line with its amount is saved untouched with the same amount, and warns of nothing', async () => {
    const user = userEvent.setup();
    conFacturado(guardada('1.25', [{ item_id: 1, codigo: 'AX23', monto_unit: '5.00' }, { item_id: 2, codigo: 'AX53' }]));
    api.put.mockResolvedValue({ data: TACTICAL_REBATE });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in&editar=1');
    await screen.findByDisplayValue(TACTICAL_REBATE.nombre);
    expect(screen.getByLabelText('Monto de la línea 1')).toHaveValue('1,25');

    await user.click(screen.getAllByRole('button', { name: 'Guardar cambios' })[0]);
    const dialogo = screen.getByRole('dialog', { name: '¿Guardar los cambios?' });
    expect(dialogo).not.toHaveTextContent('sin monto');
    await user.click(within(dialogo).getByRole('button', { name: 'Guardar cambios' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(api.put.mock.calls[0][1].lineas).toEqual([
      expect.objectContaining({ valor: 1.25, grupos: [], items: [{ item_id: 1, monto_unit: 5 }, { item_id: 2 }] }),
    ]);
  });
});

describe('leaving', () => {
  it('asks before discarding and goes back to the Tacticals tab', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    const dialog = screen.getByRole('dialog', { name: '¿Descartar el tactical?' });
    await user.click(within(dialog).getByRole('button', { name: 'Seguir editando' }));
    expect(screen.queryByRole('dialog', { name: '¿Descartar el tactical?' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: '¿Descartar el tactical?' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancelar' }));
    await user.click(screen.getByRole('button', { name: 'Descartar' }));
    expect(await screen.findByText('Listado de sell in?tab=tacticals')).toBeInTheDocument();
  });

  it('keeps the focus inside the discard dialog and gives it back to Cancelar', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');
    const cancelar = screen.getByRole('button', { name: 'Cancelar' });
    await user.click(cancelar);
    const dialog = screen.getByRole('dialog', { name: '¿Descartar el tactical?' });
    expect(within(dialog).getByRole('button', { name: 'Seguir editando' })).toHaveFocus();
    await user.tab();
    expect(within(dialog).getByRole('button', { name: 'Descartar' })).toHaveFocus();
    await user.tab();
    expect(within(dialog).getByRole('button', { name: 'Seguir editando' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(cancelar).toHaveFocus();
  });
});

describe('Renovar', () => {
  it("opens prefilled from the tactical's detail with new dates to pick, and creates a NEW tactical", async () => {
    const user = userEvent.setup();
    const original = { ...TACTICAL_BPS, fecha_desde: '2026-11-01', fecha_hasta: '2026-11-30' };
    api.get.mockImplementation((url) =>
      url === '/tacticals/1' ? Promise.resolve({ data: original }) : Promise.resolve({ data: {} }),
    );
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&renovar=1');

    expect(await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27')).toBeInTheDocument();
    expect(screen.getByLabelText('Desde')).toHaveValue('');
    expect(screen.getByLabelText('Hasta')).toHaveValue('');
    await user.type(screen.getByLabelText('Desde'), '2026-12-01');
    await user.type(screen.getByLabelText('Hasta'), '2026-12-31');
    await user.click(crear());

    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    const [url, body] = api.post.mock.calls[0];
    expect(url).toBe('/tacticals');
    expect(body).toMatchObject({ tipo: 'sell_out', nombre: 'Tacticals BPS Noviembre Q1FY27', marcas: ['HP'] });
    expect((({ fecha_desde, fecha_hasta }) => ({ fecha_desde, fecha_hasta }))(body)).toEqual({
      fecha_desde: '2026-12-01',
      fecha_hasta: '2026-12-31',
    });
    expect(body.lineas).toEqual([
      { alcance: 'productos', item_ids: [101, 102], modo_monto: 'por_unidad', valor: 220, tope_unidades: 90, tope_monto: null, tope_por_producto: true },
      { alcance: 'productos', item_ids: [201, 202], modo_monto: 'por_unidad', valor: 12, tope_unidades: 300, tope_monto: 3000, tope_por_producto: false },
    ]);
    expect(api.patch).not.toHaveBeenCalled();
  });

  it('shows no form until the tactical to renew arrives, so nothing typed is overwritten', async () => {
    let responder;
    api.get.mockImplementation((url) =>
      url === '/tacticals/1' ? new Promise((resolve) => (responder = resolve)) : Promise.resolve({ data: {} }),
    );
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&renovar=1');

    expect(await screen.findByRole('status')).toHaveTextContent('Cargando el tactical a renovar…');
    expect(screen.queryByLabelText('Desde')).not.toBeInTheDocument();
    expect(crear()).toBeDisabled();
    responder({ data: TACTICAL_BPS });

    expect(await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27')).toBeInTheDocument();
    expect(screen.queryByText('Cargando el tactical a renovar…')).not.toBeInTheDocument();
  });

  it('reads the tactical to renew once, even after the official stores arrive', async () => {
    api.get.mockImplementation((url) =>
      url === '/tacticals/1' ? Promise.resolve({ data: TACTICAL_BPS }) : Promise.resolve({ data: {} }),
    );
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&renovar=1');

    expect(await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27')).toBeInTheDocument();
    expect(api.get.mock.calls.filter(([url]) => url === '/tacticals/1')).toHaveLength(1);
  });

  it('says so when the tactical to renew cannot be read', async () => {
    api.get.mockImplementation((url) => (url === '/tacticals/1' ? Promise.reject(new Error('500')) : Promise.resolve({ data: {} })));
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&renovar=1');

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar el tactical a renovar.');
  });
});

describe('Editar (SISO S8)', () => {
  const guardar = () => screen.getAllByRole('button', { name: 'Guardar cambios' })[0];
  const conDetalle = (detalle) =>
    api.get.mockImplementation((url) =>
      url === '/tacticals/1' ? Promise.resolve({ data: detalle }) : Promise.resolve({ data: {} }),
    );

  it('opens with its dates, confirms what is recomputed and replaces the same tactical', async () => {
    const user = userEvent.setup();
    conDetalle(TACTICAL_BPS);
    api.put.mockResolvedValue({ data: TACTICAL_BPS });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');

    expect(await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27')).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Editar tactical');
    expect(screen.getByLabelText('Desde')).toHaveValue('2026-11-01');
    expect(screen.getByLabelText('Hasta')).toHaveValue('2026-11-30');
    await user.click(guardar());

    const dialogo = screen.getByRole('dialog', { name: '¿Guardar los cambios?' });
    expect(dialogo).toHaveTextContent('Ya aplicó USD 20.544 en 252 unidades: se recalcula con los datos nuevos');
    expect(api.put).not.toHaveBeenCalled();
    await user.click(within(dialogo).getByRole('button', { name: 'Guardar cambios' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    const [url, body] = api.put.mock.calls[0];
    expect(url).toBe('/tacticals/1');
    expect(body).toMatchObject({ tipo: 'sell_out', fecha_desde: '2026-11-01', fecha_hasta: '2026-11-30' });
    expect(api.post).not.toHaveBeenCalled();
    expect(await screen.findByText('Listado de sell in?tab=tacticals')).toBeInTheDocument();
  });

  it('a stored sell in total amount stays one: it saves as a total with its split (T5 PR A)', async () => {
    const user = userEvent.setup();
    const total = { ...TACTICAL_REBATE.lineas[0], modo_monto: 'monto_total', valor: '300000', reparto_criterio: 'iguales' };
    conDetalle({ ...TACTICAL_REBATE, lineas: [total] });
    api.put.mockResolvedValue({ data: TACTICAL_REBATE });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in&editar=1');

    expect(await screen.findByDisplayValue(TACTICAL_REBATE.nombre)).toBeInTheDocument();
    expect(within(linea(1)).getByRole('button', { name: 'monto total' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(guardar());
    await user.click(within(screen.getByRole('dialog', { name: '¿Guardar los cambios?' })).getByRole('button', { name: 'Guardar cambios' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(api.put.mock.calls[0][1].lineas).toEqual([
      expect.objectContaining({ alcance: 'marca', marca: 'HP', modo_monto: 'monto_total', valor: 300000, reparto_criterio: 'iguales' }),
    ]);
  });

  it('an invoice line with items to review says how many, and saving sends its item list (sell in factura items)', async () => {
    const user = userEvent.setup();
    const factura = {
      ...TACTICAL_REBATE.lineas[0],
      alcance: 'factura',
      marca: null,
      modo_monto: 'porcentaje',
      valor: '7',
      pedido_compra_id: 9002,
      pedido_numero: 'OC 12346',
      grupos: [],
      items: [{ item_id: 4509, porcentaje: '8', monto_unit: null, grupo: null, sin_descuento: false }],
      items_sin_cargar: 2,
      items_sin_porcentaje: 1,
    };
    conDetalle({ ...TACTICAL_REBATE, lineas: [factura] });
    api.put.mockResolvedValue({ data: TACTICAL_REBATE });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_in&editar=1');

    expect(await screen.findByText(
      'Hay ítems para revisar en las facturas de este tactical: 2 ítems nuevos sin cargar, 1 sin % para costo SI.',
    )).toBeInTheDocument();
    await user.click(guardar());
    await user.click(within(screen.getByRole('dialog', { name: '¿Guardar los cambios?' })).getByRole('button', { name: 'Guardar cambios' }));

    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(api.put.mock.calls[0][1].lineas).toEqual([
      expect.objectContaining({ alcance: 'factura', pedido_compra_id: 9002, grupos: [], items: [{ item_id: 4509, porcentaje: 8 }] }),
    ]);
  });

  it('a sell out loaded by mistake is saved as sell in, warning that the set al_cobro rate is discarded', async () => {
    const user = userEvent.setup();
    conDetalle({ ...TACTICAL_BPS, lineas: TACTICAL_BPS.lineas.map((l) => ({ ...l, tc_al_cobro: '1450.000000' })) });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
    await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

    await user.click(within(screen.getByRole('group', { name: 'Tipo' })).getByRole('button', { name: 'Sell in' }));
    await user.click(guardar());

    expect(screen.getByRole('dialog', { name: '¿Guardar los cambios?' })).toHaveTextContent(
      'Se descarta el tipo de cambio al cobro cargado (1.450): vas a tener que cargarlo de nuevo.',
    );
  });

  it("keeps editing with the server's refusal on screen (a collected tactical)", async () => {
    const user = userEvent.setup();
    conDetalle(TACTICAL_BPS);
    api.put.mockRejectedValue({
      response: { status: 409, data: { error: { message: 'El tactical está cobrado: primero deshacé el cobro' } } },
    });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
    await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

    await user.click(guardar());
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Guardar cambios' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('primero deshacé el cobro');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByDisplayValue('Tacticals BPS Noviembre Q1FY27')).toBeInTheDocument();
  });

  describe('a collected tactical (owner 18/12: the full form, its money stays until the collection is undone)', () => {
    const COBRADO = { ...TACTICAL_BPS, cobranza: { fecha_cobro: '2026-11-09', medio: 'nc', nc_numero: '0001-123' } };

    it('opens the full form, says what can change and saves the safe fields with PATCH, no confirmation', async () => {
      const user = userEvent.setup();
      conDetalle(COBRADO);
      api.patch.mockResolvedValue({ data: COBRADO });
      renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');

      const nombre = await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');
      expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Editar tactical');
      expect(screen.getByRole('note')).toHaveTextContent(
        'Este tactical está cobrado: podés cambiar el nombre, la nota, la fecha hasta y los topes. Para cambiar montos o líneas, primero deshacé el cobro.',
      );
      await user.clear(nombre);
      await user.type(nombre, 'BPS Noviembre');
      const tope = screen.getByLabelText('Tope de unidades, línea 2');
      await user.clear(tope);
      await user.type(tope, '400');
      await user.click(guardar());

      await waitFor(() => expect(api.patch).toHaveBeenCalledTimes(1));
      expect(api.patch).toHaveBeenCalledWith('/tacticals/1', { nombre: 'BPS Noviembre', lineas: [{ linea: 2, tope_unidades: 400 }] });
      expect(api.put).not.toHaveBeenCalled();
      expect(screen.queryByRole('dialog', { name: '¿Guardar los cambios?' })).not.toBeInTheDocument();
      expect(await screen.findByText('Tactical actualizado: BPS Noviembre · 2 líneas.')).toBeInTheDocument();
    });

    it('a money change is not sent: it asks to undo the collection first', async () => {
      const user = userEvent.setup();
      conDetalle(COBRADO);
      renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
      await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

      const monto = screen.getByLabelText('Monto de la línea 2');
      await user.clear(monto);
      await user.type(monto, '15');
      await user.click(guardar());

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'El tactical está cobrado: solo se guardan el nombre, la nota, la fecha hasta y los topes. Para cambiar el resto, primero deshacé el cobro.',
      );
      expect(api.patch).not.toHaveBeenCalled();
      expect(api.put).not.toHaveBeenCalled();
    });

    it('a start date change is not sent either', async () => {
      const user = userEvent.setup();
      conDetalle(COBRADO);
      renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
      await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

      const desde = screen.getByLabelText('Desde');
      await user.clear(desde);
      await user.type(desde, '2026-11-05');
      await user.click(guardar());

      expect(await screen.findByRole('alert')).toHaveTextContent('Para cambiar el resto, primero deshacé el cobro.');
      expect(api.patch).not.toHaveBeenCalled();
    });

    it('nothing changed: no request, back to the list', async () => {
      const user = userEvent.setup();
      conDetalle(COBRADO);
      renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
      await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

      await user.click(guardar());

      expect(await screen.findByText('Listado de sell in?tab=tacticals')).toBeInTheDocument();
      expect(api.patch).not.toHaveBeenCalled();
      expect(api.put).not.toHaveBeenCalled();
    });

    it("keeps editing with the server's refusal on screen (a cap below what was used)", async () => {
      const user = userEvent.setup();
      conDetalle(COBRADO);
      api.patch.mockRejectedValue({
        response: { status: 400, data: { error: { message: 'Línea 2: el tope de unidades no puede ser menor a lo usado (132)' } } },
      });
      renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
      await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

      const tope = screen.getByLabelText('Tope de unidades, línea 2');
      await user.clear(tope);
      await user.type(tope, '100');
      await user.click(guardar());

      expect(await screen.findByRole('alert')).toHaveTextContent('Línea 2: el tope de unidades no puede ser menor a lo usado (132)');
      expect(api.patch).toHaveBeenCalledWith('/tacticals/1', { lineas: [{ linea: 2, tope_unidades: 100 }] });
      expect(guardar()).toBeEnabled();
      expect(screen.getByDisplayValue('100')).toBeInTheDocument();
    });
  });

  it('says so when the tactical to edit cannot be read', async () => {
    api.get.mockImplementation((url) => (url === '/tacticals/1' ? Promise.reject(new Error('500')) : Promise.resolve({ data: {} })));
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');

    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo cargar el tactical a editar.');
  });
});

describe('approval (handoffs/tacticals-aprobacion-plan.md S8)', () => {
  const guardar = () => screen.getAllByRole('button', { name: 'Guardar cambios' })[0];
  const conDetalle = (detalle) =>
    api.get.mockImplementation((url) =>
      url === '/tacticals/1' ? Promise.resolve({ data: detalle }) : Promise.resolve({ data: {} }),
    );

  it('a new tactical says it waits for approval before applying, and the notice after creating says so', async () => {
    const user = userEvent.setup();
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out');

    expect(screen.getByRole('note')).toHaveTextContent(
      'Al crearlo queda pendiente de aprobación: no aplica a ninguna venta hasta que lo aprueben.',
    );
    await fillHeader(user);
    await pickProducts(user, 1, 'aio hp g2', ['AIO HP G2 R5 16G 512 W11H']);
    await user.type(within(linea(1)).getByLabelText('Monto de la línea 1'), '220');
    await user.click(crear());

    expect(await screen.findByText(/Queda pendiente de aprobación\.$/)).toBeInTheDocument();
  });

  it('editing an approved tactical warns that changing money sends it back to pending', async () => {
    conDetalle({ ...TACTICAL_BPS, estado: 'activo' });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
    await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

    expect(screen.getByRole('note')).toHaveTextContent(
      'Está aprobado: si cambiás montos, topes, fechas o alcance vuelve a quedar pendiente de aprobación y deja de aplicar hasta que lo aprueben de nuevo. El nombre y la nota no.',
    );
  });

  it('editing a pending tactical says it is still pending', async () => {
    conDetalle({ ...TACTICAL_BPS, estado: 'pendiente' });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
    await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

    expect(screen.getByRole('note')).toHaveTextContent('Sigue pendiente de aprobación: no aplica hasta que lo aprueben.');
  });

  it('after a save that sent it back, the notice says it is pending again', async () => {
    const user = userEvent.setup();
    conDetalle({ ...TACTICAL_BPS, estado: 'activo' });
    api.put.mockResolvedValue({ data: { ...TACTICAL_BPS, estado: 'pendiente' } });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
    await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

    await user.click(guardar());
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Guardar cambios' }));

    expect(await screen.findByText(/Volvió a quedar pendiente de aprobación\.$/)).toBeInTheDocument();
  });

  it('after a save that kept it approved, the notice is the previous one', async () => {
    const user = userEvent.setup();
    conDetalle({ ...TACTICAL_BPS, estado: 'activo' });
    api.put.mockResolvedValue({ data: { ...TACTICAL_BPS, estado: 'activo' } });
    renderAt('/sell-in/tactical/nuevo?tipo=sell_out&editar=1');
    await screen.findByDisplayValue('Tacticals BPS Noviembre Q1FY27');

    await user.click(guardar());
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Guardar cambios' }));

    expect(await screen.findByText('Tactical actualizado: Tacticals BPS Noviembre Q1FY27 · 2 líneas.')).toBeInTheDocument();
  });
});
