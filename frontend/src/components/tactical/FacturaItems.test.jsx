/**
 * The items grid of a tactical's invoice line (sell in factura items S1-S5, design §3 UI flow), driven through
 * TacticalLinea in a holder that keeps the line like the page. Data shaped like the design's mock (numbers made up):
 * a USD invoice of six Epson items.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useState } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TacticalLinea from './TacticalLinea';
import { cuerpoDe, nuevaLinea, problemaDe } from './tacticalLineas';
import { listaDeGuardada } from './facturaItems';
import api from '../../services/api';

const item = (item_id, codigo, descripcion, categoria, cantidad, precio, neto, extra = {}) => ({
  item_id,
  codigo,
  descripcion,
  categoria,
  cantidad,
  precio_unit: precio,
  neto,
  moneda: 'USD',
  costo: precio,
  moneda_costo: 'USD',
  sin_cargar: false,
  ...extra,
});

const FACTURADO = {
  pedido_id: 323,
  facturado: true,
  moneda: 'USD',
  tipo_cambio: '1450',
  tasa_bna: '1480',
  items: [
    item(4509, 'L3350', 'L3350 Multifunción EcoTank', 'Impresoras', 40, '240.00', '9600.00'),
    item(4512, 'L5590', 'L5590 Multifunción EcoTank', 'Impresoras', 30, '340.00', '10200.00'),
    item(4498, 'L1250', 'L1250 EcoTank', 'Impresoras', 50, '150.00', '7500.00'),
    item(4502, 'L3250', 'L3250 EcoTank', 'Impresoras', 30, '200.00', '6000.00'),
    item(4601, 'T544', 'T544 Botella negro', 'Suministros', 200, '9.00', '1800.00'),
    item(4700, 'USB', 'Cable USB Epson', 'Accesorios', 20, '4.00', '80.00'),
  ],
};

const OPERACION = { id: 323, numero: 'P-02-2026-00288', facturas: [] };
const FORM = {
  tipo: 'sell_in',
  nombre: 'Epson',
  marcas: ['EPSON'],
  referencia: '',
  fechaDesde: '',
  fechaHasta: '',
  moneda: 'USD',
  tcModo: 'al_cobro',
  tipoCambio: '',
  incluyeIva: false,
  acumulable: true,
  nota: '',
};

let ultima;
function Holder({ inicial = {}, moneda = 'USD' }) {
  const [linea, setLinea] = useState(() => ({
    ...nuevaLinea(),
    alcance: 'factura',
    modo: 'porcentaje',
    monto: '7',
    facturas: [OPERACION],
    ...inicial,
  }));
  ultima = linea;
  return (
    <TacticalLinea
      linea={linea}
      n={1}
      tipo="sell_in"
      moneda={moneda}
      tcModo="al_cobro"
      marcas={[]}
      categorias={[]}
      abierto={false}
      onAbrir={() => {}}
      onCerrar={() => {}}
      onCambiar={setLinea}
      onDuplicar={() => {}}
      onEliminar={() => {}}
    />
  );
}

const grilla = () => screen.findByRole('region', { name: 'Ítems de la factura' });
const filaDe = (codigo) => screen.getByRole('checkbox', { name: `Elegir ${codigo}` }).closest('tr');
const pie = () => screen.getByText('Total sell in de la factura (neto sin IVA)').closest('tr');

async function tildar(user, ...codigos) {
  for (const codigo of codigos) await user.click(screen.getByRole('checkbox', { name: `Elegir ${codigo}` }));
}

async function agruparComo(user, nombre, valor, unidad, criterio) {
  await user.click(screen.getByRole('button', { name: 'Agrupar…' }));
  const panel = screen.getByRole('group', { name: 'Agrupar ítems' });
  await user.type(within(panel).getByLabelText('Nombre del grupo'), nombre);
  await user.type(within(panel).getByLabelText('Valor del grupo nuevo'), valor);
  await user.click(within(panel).getByRole('button', { name: unidad }));
  if (criterio) await user.selectOptions(within(panel).getByLabelText('Reparto del grupo nuevo'), criterio);
  await user.click(within(panel).getByRole('button', { name: 'Agrupar' }));
}

async function ponerValor(user, valor, unidad) {
  await user.click(screen.getByRole('button', { name: 'Poner valor…' }));
  const panel = screen.getByRole('group', { name: 'Poner valor' });
  await user.type(within(panel).getByLabelText('Valor propio'), valor);
  await user.click(within(panel).getByRole('button', { name: unidad }));
  await user.click(within(panel).getByRole('button', { name: 'Aplicar' }));
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation((url) =>
    url.endsWith('/facturado') ? Promise.resolve({ data: FACTURADO }) : Promise.resolve({ data: [] }),
  );
});

describe('FacturaItems — the items of an invoice line', () => {
  it('lists the invoiced items under a % invoice line, each with the line value, and the invoice total', async () => {
    render(<Holder />);
    const region = await grilla();

    expect(api.get).toHaveBeenCalledWith('/sell-in/compras/operaciones/323/facturado', {
      params: {},
      paramsSerializer: { indexes: null },
    });
    expect(within(region).getByText('Ítems de la factura · 6')).toBeInTheDocument();
    expect(within(region).getAllByRole('columnheader').map((c) => c.textContent)).toEqual([
      '',
      'Producto',
      'Categoría',
      'Cant.',
      'Precio unit.',
      'Neto facturado',
      'Descuento',
      'Sell in',
    ]);
    const l3350 = filaDe('L3350');
    expect(within(l3350).getByText('Impresoras')).toBeInTheDocument();
    expect(within(l3350).getByText('USD 240,00')).toBeInTheDocument();
    expect(within(l3350).getByText('9.600,00')).toBeInTheDocument();
    expect(within(l3350).getByText('7,00 % (línea)')).toBeInTheDocument();
    expect(within(l3350).getByText('672,00')).toBeInTheDocument();
    // 7 % of 35.180,00
    expect(within(pie()).getByText('USD 2.462,60 · 7,00 % del neto')).toBeInTheDocument();
    expect(screen.getByText('Resto de la factura')).toBeInTheDocument();
  });

  it('ticking items and "Agrupar…" with a % makes a collapsible group whose items read the group value', async () => {
    const user = userEvent.setup();
    render(<Holder />);
    await grilla();

    await tildar(user, 'L3350', 'L5590');
    expect(screen.getByText('2 seleccionados')).toBeInTheDocument();
    await agruparComo(user, 'Ecotank premium', '8', '%');

    const cabecera = screen.getByText('Grupo «Ecotank premium» · 2 ítems').closest('tr');
    expect(within(cabecera).getByLabelText('Valor del grupo Ecotank premium')).toHaveValue('8');
    expect(within(cabecera).getByText('USD 1.584,00')).toBeInTheDocument();
    expect(within(filaDe('L3350')).getByText('8,00 % del grupo')).toBeInTheDocument();
    expect(within(filaDe('L3350')).getByText('768,00')).toBeInTheDocument();
    expect(screen.getByText('Ítems de la factura · 6 · 1 grupo')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Plegar grupo Ecotank premium' }));
    expect(screen.queryByRole('checkbox', { name: 'Elegir L3350' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Desplegar grupo Ecotank premium' }));
    expect(screen.getByRole('checkbox', { name: 'Elegir L3350' })).toBeInTheDocument();
  });

  it('a group total is split by the chosen criterion, "unidades" reading as invoiced units', async () => {
    const user = userEvent.setup();
    render(<Holder />);
    await grilla();

    await tildar(user, 'L1250', 'L3250');
    await user.click(screen.getByRole('button', { name: 'Agrupar…' }));
    const panel = screen.getByRole('group', { name: 'Agrupar ítems' });
    await user.click(within(panel).getByRole('button', { name: 'monto total' }));
    expect(within(within(panel).getByLabelText('Reparto del grupo nuevo')).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Elegí cómo repartir',
      'Partes iguales por modelo',
      'Según unidades facturadas',
      'Proporcional al costo',
    ]);
    await user.type(within(panel).getByLabelText('Nombre del grupo'), 'Impresoras básicas');
    await user.type(within(panel).getByLabelText('Valor del grupo nuevo'), '500');
    await user.click(within(panel).getByRole('button', { name: 'Agrupar' }));
    expect(within(panel).getByRole('alert')).toHaveTextContent('Elegí cómo repartir el monto total.');
    await user.selectOptions(within(panel).getByLabelText('Reparto del grupo nuevo'), 'iguales');
    await user.click(within(panel).getByRole('button', { name: 'Agrupar' }));

    expect(screen.getByText('Grupo «Impresoras básicas» · 2 ítems · Partes iguales por modelo')).toBeInTheDocument();
    expect(within(filaDe('L1250')).getByText('parte del grupo')).toBeInTheDocument();
    expect(within(filaDe('L1250')).getByText('250,00')).toBeInTheDocument();
    expect(within(filaDe('L3250')).getByText('250,00')).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Reparto del grupo Impresoras básicas'), 'unidades');
    // 500 over 50 + 30 invoiced units
    expect(within(filaDe('L1250')).getByText('312,50')).toBeInTheDocument();
    expect(within(filaDe('L3250')).getByText('187,50')).toBeInTheDocument();
  });

  it('mixes % and per-unit amounts in one invoice, own values, no discount, and the footer adds them all', async () => {
    const user = userEvent.setup();
    render(<Holder />);
    await grilla();

    await tildar(user, 'L3350', 'L5590');
    await agruparComo(user, 'Ecotank premium', '8', '%');
    await tildar(user, 'L1250', 'L3250');
    await agruparComo(user, 'Impresoras básicas', '500', 'monto total', 'iguales');
    await tildar(user, 'T544');
    await ponerValor(user, '0,50', 'por unidad');
    await tildar(user, 'USB');
    await user.click(screen.getByRole('button', { name: 'Sin descuento' }));

    const t544 = filaDe('T544');
    expect(within(t544).getByLabelText('Valor propio de T544')).toHaveValue('0,50');
    expect(within(t544).getByText('propio')).toBeInTheDocument();
    expect(within(t544).getByText('100,00')).toBeInTheDocument();
    expect(within(filaDe('USB')).getByText('Sin descuento')).toBeInTheDocument();
    expect(screen.getByText('Ítems de la factura · 6 · 2 grupos, 1 propio, 1 sin descuento')).toBeInTheDocument();
    // 1.584 + 500 + 100 over 35.180,00
    expect(within(pie()).getByText('USD 2.184,00 · 6,21 % del neto')).toBeInTheDocument();

    await tildar(user, 'USB');
    await user.click(screen.getByRole('button', { name: 'Usar el de la línea' }));
    expect(within(filaDe('USB')).getByText('7,00 % (línea)')).toBeInTheDocument();
    expect(within(filaDe('USB')).getByText('5,60')).toBeInTheDocument();
  });

  it('a per-unit amount in the tactical currency converts to the invoice currency at the operation rate', async () => {
    const user = userEvent.setup();
    const ars = { ...FACTURADO, moneda: 'ARS', items: FACTURADO.items.map((i) => ({ ...i, moneda: 'ARS' })) };
    api.get.mockImplementation(() => Promise.resolve({ data: ars }));
    render(<Holder />);
    await grilla();

    await tildar(user, 'T544');
    await ponerValor(user, '0,50', 'por unidad');

    // USD 0,50 x 200 units x 1450 ARS per USD
    expect(within(filaDe('T544')).getByText('145.000,00')).toBeInTheDocument();
  });

  it('without a rate an amount that needs converting reads "sin tipo de cambio", never 0, and saving is not refused', async () => {
    const user = userEvent.setup();
    const sinTasa = {
      ...FACTURADO,
      moneda: 'ARS',
      tipo_cambio: null,
      items: FACTURADO.items.map((i) => ({ ...i, moneda: 'ARS' })),
    };
    api.get.mockImplementation(() => Promise.resolve({ data: sinTasa }));
    render(<Holder />);
    await grilla();

    await tildar(user, 'T544');
    await ponerValor(user, '0,50', 'por unidad');
    await tildar(user, 'T544', 'USB');
    await agruparComo(user, 'Cables', '100', 'monto total', 'iguales');

    // The % items still compute (no conversion); the USD amounts cannot until the operation has a rate.
    expect(within(filaDe('L3350')).getByText('672,00')).toBeInTheDocument();
    expect(within(filaDe('T544')).getByText('sin tipo de cambio')).toBeInTheDocument();
    expect(within(filaDe('USB')).getByText('sin tipo de cambio')).toBeInTheDocument();
    expect(within(filaDe('T544')).queryByText('0,00')).not.toBeInTheDocument();
    expect(within(pie()).getByText('Sin tipo de cambio: se calcula cuando la operación lo tenga')).toBeInTheDocument();
    // Same as the worker, which computes it once the rate exists: the save goes through.
    expect(problemaDe(FORM, [ultima]) ?? '').not.toMatch(/tipo de cambio|ítems/);
  });

  it('an invoiced item without its net reads "sin neto" under a %, never 0, and saving is not refused', async () => {
    const sinNeto = {
      ...FACTURADO,
      items: FACTURADO.items.map((i) => (i.codigo === 'USB' ? { ...i, neto: null } : i)),
    };
    api.get.mockImplementation(() => Promise.resolve({ data: sinNeto }));
    render(<Holder />);
    await grilla();

    expect(within(filaDe('USB')).getByText('sin neto')).toBeInTheDocument();
    expect(within(filaDe('L3350')).getByText('672,00')).toBeInTheDocument();
    expect(within(pie()).getByText('Sin neto: se calcula cuando la factura lo tenga')).toBeInTheDocument();
    expect(within(pie()).queryByText(/% del neto/)).not.toBeInTheDocument();
    expect(problemaDe(FORM, [ultima]) ?? '').not.toMatch(/neto|ítems/);
  });

  it('sends the list as the contract groups and items, every grid row written once there is one', async () => {
    const user = userEvent.setup();
    render(<Holder />);
    await grilla();

    await tildar(user, 'L1250', 'L3250');
    await agruparComo(user, 'Impresoras básicas', '500', 'monto total', 'costo');
    await tildar(user, 'T544');
    await ponerValor(user, '0,50', 'por unidad');
    await tildar(user, 'L5590');
    await ponerValor(user, '8', '%');
    await tildar(user, 'USB');
    await user.click(screen.getByRole('button', { name: 'Sin descuento' }));

    const [cuerpo] = cuerpoDe(FORM, [ultima]).body.lineas;
    expect(cuerpo.grupos).toEqual([{ nombre: 'Impresoras básicas', tipo: 'monto_total', valor: 500, reparto_criterio: 'costo' }]);
    expect(cuerpo.items).toEqual([
      { item_id: 4498, grupo: 'Impresoras básicas' },
      { item_id: 4502, grupo: 'Impresoras básicas' },
      { item_id: 4509 },
      { item_id: 4512, porcentaje: 8 },
      { item_id: 4601, monto_unit: 0.5 },
      { item_id: 4700, sin_descuento: true },
    ]);
  });

  it('flags an invoiced item missing from the saved list until it gets a value, asking with the bonus and the pick', async () => {
    const user = userEvent.setup();
    const conNuevo = {
      ...FACTURADO,
      items: FACTURADO.items.map((i) => (i.item_id === 4700 ? { ...i, sin_cargar: true } : i)),
    };
    api.get.mockImplementation(() => Promise.resolve({ data: conNuevo }));
    const guardada = listaDeGuardada(
      [],
      FACTURADO.items.filter((i) => i.item_id !== 4700).map((i) => ({ item_id: i.item_id })),
    );
    render(<Holder inicial={{ facturas: [{ ...OPERACION, facturasCt: [501], bonoId: 9, lista: guardada }] }} />);
    await grilla();

    expect(api.get).toHaveBeenCalledWith('/sell-in/compras/operaciones/323/facturado', {
      params: { facturas: [501], bono_id: 9 },
      paramsSerializer: { indexes: null },
    });
    expect(within(filaDe('USB')).getByText('Ítem nuevo sin cargar')).toBeInTheDocument();
    expect(within(filaDe('USB')).getByText('—')).toBeInTheDocument();
    expect(screen.getByText('Ítems de la factura · 6 · 1 ítem nuevo sin cargar')).toBeInTheDocument();

    await tildar(user, 'USB');
    await user.click(screen.getByRole('button', { name: 'Usar el de la línea' }));

    expect(within(filaDe('USB')).queryByText('Ítem nuevo sin cargar')).not.toBeInTheDocument();
    expect(screen.getByText('Ítems de la factura · 6')).toBeInTheDocument();
  });

  it("a saved group's fixed shares show as stored until the group changes, then it is split again", async () => {
    const user = userEvent.setup();
    const guardada = listaDeGuardada(
      [{ nombre: 'Básicas', tipo: 'monto_total', valor: '500.00', reparto_criterio: 'costo' }],
      [
        { item_id: 4498, grupo: 'Básicas', cuota: '200.00' },
        { item_id: 4502, grupo: 'Básicas', cuota: '300.00' },
        ...[4509, 4512, 4601, 4700].map((item_id) => ({ item_id })),
      ],
    );
    render(<Holder inicial={{ facturas: [{ ...OPERACION, lista: guardada }] }} />);
    await grilla();

    expect(within(filaDe('L1250')).getByText('200,00')).toBeInTheDocument();
    expect(within(filaDe('L3250')).getByText('300,00')).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText('Reparto del grupo Básicas'), 'iguales');
    expect(within(filaDe('L1250')).getByText('250,00')).toBeInTheDocument();
    expect(within(filaDe('L3250')).getByText('250,00')).toBeInTheDocument();
  });

  it('flags an item its % purchase left without a costo SI percentage, and counts it', async () => {
    const conAviso = {
      ...FACTURADO,
      items: FACTURADO.items.map((i) => (i.item_id === 4601 ? { ...i, sin_porcentaje: true } : i)),
    };
    api.get.mockImplementation(() => Promise.resolve({ data: conAviso }));
    render(<Holder />);
    await grilla();

    expect(within(filaDe('T544')).getByText('Sin % para costo SI')).toBeInTheDocument();
    expect(screen.getByText('Ítems de la factura · 6 · 1 sin % para costo SI')).toBeInTheDocument();
  });

  it('an operation not invoiced yet shows its OC lines and no total yet', async () => {
    const oc = {
      ...FACTURADO,
      facturado: false,
      moneda: null,
      items: FACTURADO.items.map((i) => ({ ...i, precio_unit: null, neto: null, moneda: null })),
    };
    api.get.mockImplementation(() => Promise.resolve({ data: oc }));
    render(<Holder />);
    await grilla();

    expect(screen.getByText(/según la orden de compra, sin factura todavía/)).toBeInTheDocument();
    expect(within(pie()).getByText('Se calcula cuando ingrese la factura')).toBeInTheDocument();
  });

  describe('a per-unit line (owner 2026-12-29: it asks for no amount, each product has its own)', () => {
    const PRODUCTO = 'Monto por unidad de ';
    const vacia = { modo: 'por_unidad', monto: '' };

    it('has an amount to type on each product, none on the line, and an empty product gets nothing', async () => {
      const user = userEvent.setup();
      render(<Holder inicial={vacia} />);
      const region = await grilla();

      expect(screen.queryByLabelText('Monto de la línea 1')).not.toBeInTheDocument();
      expect(screen.queryByText('Resto de la factura')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Usar el de la línea' })).not.toBeInTheDocument();
      expect(within(region).getByText('Ítems de la factura · 6 · 6 sin monto')).toBeInTheDocument();
      expect(within(region).getByText(/Ningún producto tiene monto todavía/)).toBeInTheDocument();

      await user.type(screen.getByLabelText(`${PRODUCTO}L3350`), '2,50');

      expect(screen.getByLabelText(`${PRODUCTO}L3350`)).toHaveValue('2,50');
      expect(screen.getByLabelText(`${PRODUCTO}L3350`)).toHaveFocus();
      expect(within(filaDe('L3350')).getByText('100,00')).toBeInTheDocument();
      expect(within(pie()).getByText(/^USD 100,00/)).toBeInTheDocument();
      expect(within(region).getByText('Ítems de la factura · 6 · 1 propio, 5 sin monto')).toBeInTheDocument();
      expect(within(region).getByText('Un producto sin monto no recibe descuento.')).toBeInTheDocument();
      expect(cuerpoDe(FORM, [ultima]).body.lineas[0]).toMatchObject({ valor: null, modo_monto: 'por_unidad' });

      await user.clear(screen.getByLabelText(`${PRODUCTO}L3350`));
      expect(within(region).getByText('Ítems de la factura · 6 · 6 sin monto')).toBeInTheDocument();
    });

    it('a group is offered per unit, and its products are not left without an amount', async () => {
      const user = userEvent.setup();
      render(<Holder inicial={vacia} />);
      await grilla();

      await tildar(user, 'L3350', 'L5590');
      await agruparComo(user, 'Premium', '5', 'por unidad');

      expect(within(filaDe('L3350')).getByText('USD 5,00 por unidad del grupo')).toBeInTheDocument();
      expect(screen.getByText('Ítems de la factura · 6 · 1 grupo, 4 sin monto')).toBeInTheDocument();
      await tildar(user, 'USB');
      await user.click(screen.getByRole('button', { name: 'Poner valor…' }));
      expect(within(screen.getByRole('group', { name: 'Poner valor' })).getByRole('button', { name: 'por unidad' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
    });

    it('changing from % leaves its products without an amount, and back to % they take the line value again', async () => {
      const user = userEvent.setup();
      render(<Holder />);
      await grilla();
      const unidad = screen.getByRole('group', { name: 'Unidad del monto, línea 1' });

      await user.click(within(unidad).getByRole('button', { name: 'por unidad' }));
      expect(screen.getByLabelText(`${PRODUCTO}L3350`)).toHaveValue('');
      expect(within(pie()).queryByText(/2\.462/)).not.toBeInTheDocument();

      await user.click(within(unidad).getByRole('button', { name: '%' }));
      expect(screen.getByLabelText('Monto de la línea 1')).toHaveValue('7');
      expect(within(filaDe('L3350')).getByText('7,00 % (línea)')).toBeInTheDocument();
    });

    it('a stored line keeps its amount in sight and editable, for the products without one', async () => {
      const user = userEvent.setup();
      render(<Holder inicial={{ modo: 'por_unidad', monto: '1', montoGuardado: true }} />);
      await grilla();

      expect(screen.getByLabelText('Monto de la línea 1')).toHaveValue('1');
      expect(screen.getByText('Para los productos sin monto')).toBeInTheDocument();
      expect(within(filaDe('L3350')).getByText('USD 1,00 por unidad (línea)')).toBeInTheDocument();
      expect(screen.getByText('Ítems de la factura · 6')).toBeInTheDocument();

      await user.clear(screen.getByLabelText('Monto de la línea 1'));
      expect(screen.getByLabelText('Monto de la línea 1')).toBeInTheDocument();
      expect(screen.getByLabelText(`${PRODUCTO}L3350`)).toHaveValue('');
    });

    it('a product of a later invoice keeps its flag until someone writes its amount', async () => {
      const user = userEvent.setup();
      const guardada = listaDeGuardada(
        [],
        FACTURADO.items.filter((i) => i.item_id !== 4700).map((i) => ({ item_id: i.item_id, codigo: i.codigo, monto_unit: '1.00' })),
      );
      render(<Holder inicial={{ ...vacia, facturas: [{ ...OPERACION, lista: guardada }] }} />);
      await grilla();
      expect(within(filaDe('USB')).getByText('Ítem nuevo sin cargar')).toBeInTheDocument();

      await user.type(screen.getByLabelText(`${PRODUCTO}USB`), '0,25');

      expect(within(filaDe('USB')).queryByText('Ítem nuevo sin cargar')).not.toBeInTheDocument();
      expect(screen.getByLabelText(`${PRODUCTO}USB`)).toHaveValue('0,25');
      expect(cuerpoDe(FORM, [ultima]).body.lineas[0].items).toContainEqual({ item_id: 4700, monto_unit: 0.25 });
    });
  });

  it('a whole-invoice total line has no grid, nor does a line on products', async () => {
    const { unmount } = render(<Holder inicial={{ modo: 'monto_total', monto: '15000' }} />);
    expect(screen.queryByRole('region', { name: 'Ítems de la factura' })).not.toBeInTheDocument();
    unmount();
    render(<Holder inicial={{ alcance: 'productos', facturas: [], modo: 'porcentaje' }} />);
    expect(screen.queryByRole('region', { name: 'Ítems de la factura' })).not.toBeInTheDocument();
    expect(api.get).not.toHaveBeenCalled();
  });
});
