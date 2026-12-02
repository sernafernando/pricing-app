/**
 * TacticalDatos (the type and data card of Nuevo tactical) and TacticalDescartar (its discard dialog).
 */
import { describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TacticalDatos from './TacticalDatos';
import TacticalDescartar from './TacticalDescartar';

const FORM = {
  tipo: 'sell_out',
  nombre: '',
  marcas: [],
  referencia: '',
  fechaDesde: '',
  fechaHasta: '',
  moneda: 'USD',
  tcModo: 'al_cobro',
  tipoCambio: '',
  incluyeIva: false,
  acumulable: true,
  todasTiendas: true,
  topeCompartido: false,
  tiendaKeys: ['ml', 'tienda_nube', 'fuera'],
  nota: '',
};

function Holder({ inicial = {}, onTipo = vi.fn(), tiposNoDisponibles, onForm = vi.fn(), alcancePorTienda }) {
  const [form, setForm] = useState({ ...FORM, ...inicial });
  onForm(form);
  return (
    <TacticalDatos
      form={form}
      onChange={(cambios) => setForm((f) => ({ ...f, ...cambios }))}
      onTipo={onTipo}
      tiposNoDisponibles={tiposNoDisponibles}
      marcas={['HP', 'TP-Link']}
      alcancePorTienda={alcancePorTienda}
    />
  );
}

function TacticalDatosHolder({ onForm }) {
  const [form, setForm] = useState(FORM);
  onForm(form);
  return (
    <TacticalDatos
      form={form}
      onChange={(cambios) => setForm((f) => ({ ...f, ...cambios }))}
      onTipo={vi.fn()}
      gruposTiendas={[{ value: '57997', ids: ['57997'], label: 'GaussOnline' }]}
      alcancePorTienda
    />
  );
}

function TacticalDatosConTope() {
  const [form, setForm] = useState(FORM);
  return (
    <TacticalDatos
      form={form}
      onChange={(cambios) => setForm((f) => ({ ...f, ...cambios }))}
      onTipo={vi.fn()}
      gruposTiendas={[{ value: '57997', ids: ['57997'], label: 'GaussOnline' }]}
      ejemploTope={100}
      alcancePorTienda
    />
  );
}

describe('TacticalDatos', () => {
  it('offers the types the user can manage and says which is on', async () => {
    const user = userEvent.setup();
    const onTipo = vi.fn();
    render(<Holder onTipo={onTipo} tiposNoDisponibles={['sell_in']} />);
    const tipo = screen.getByRole('group', { name: 'Tipo' });
    expect(within(tipo).getByRole('button', { name: 'Sell out' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(tipo).getByRole('button', { name: 'Sell in' })).toBeDisabled();
    expect(screen.getByRole('heading', { name: 'Datos del tactical' })).toBeInTheDocument();
    await user.click(within(tipo).getByRole('button', { name: 'Sell in' }));
    expect(onTipo).not.toHaveBeenCalled();
  });

  it('switches the type through onTipo', async () => {
    const user = userEvent.setup();
    const onTipo = vi.fn();
    render(<Holder onTipo={onTipo} />);
    await user.click(within(screen.getByRole('group', { name: 'Tipo' })).getByRole('button', { name: 'Sell in' }));
    expect(onTipo).toHaveBeenCalledWith('sell_in');
  });

  it('fills the data as typed', async () => {
    const user = userEvent.setup();
    const onForm = vi.fn();
    render(<Holder onForm={onForm} />);
    await user.type(screen.getByLabelText('Nombre'), 'Tacticals BPS');
    await user.selectOptions(screen.getByLabelText('Marca'), 'HP');
    await user.type(screen.getByLabelText('Referencia de la marca'), 'Q1 FY27');
    await user.type(screen.getByLabelText('Desde'), '2026-11-01');
    await user.type(screen.getByLabelText('Hasta'), '2026-11-30');
    await user.click(screen.getByLabelText('Los montos incluyen IVA'));
    await user.click(screen.getByLabelText('Se acumula con otras campañas'));
    await user.type(screen.getByLabelText('Nota'), 'Acuerdo 77');
    expect(screen.getByText('Un tope para cada tienda o canal')).toBeInTheDocument();
    expect(onForm).toHaveBeenLastCalledWith({
      ...FORM,
      nombre: 'Tacticals BPS',
      marcas: ['HP'],
      referencia: 'Q1 FY27',
      fechaDesde: '2026-11-01',
      fechaHasta: '2026-11-30',
      incluyeIva: true,
      acumulable: false,
      nota: 'Acuerdo 77',
    });
  });

  it('takes several brands as chips and drops one with its X (owner: "selector multiple")', async () => {
    const user = userEvent.setup();
    const onForm = vi.fn();
    render(<Holder onForm={onForm} />);
    await user.selectOptions(screen.getByLabelText('Marca'), 'HP');
    await user.selectOptions(screen.getByLabelText('Marca'), 'TP-Link');
    expect(onForm).toHaveBeenLastCalledWith(expect.objectContaining({ marcas: ['HP', 'TP-Link'] }));
    expect(screen.getByRole('button', { name: 'Quitar HP' })).toBeInTheDocument();
    // A chosen brand is no longer offered; the select goes back to its prompt.
    expect(within(screen.getByLabelText('Marca')).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Agregar otra marca',
    ]);
    await user.click(screen.getByRole('button', { name: 'Quitar HP' }));
    expect(onForm).toHaveBeenLastCalledWith(expect.objectContaining({ marcas: ['TP-Link'] }));
    expect(screen.getByText('Se usa para filtrar los tacticals por marca. Podés elegir más de una.')).toBeInTheDocument();
  });

  // Owner (2026-12-02): "el selector de tienda está, lo que no está es el de ventas por fuera y tienda nube"; "tiene
  // que ser el de ml, web, por fuera, y luego ml tiene el filtro de tienda dentro".
  it('offers Mercado Libre, Web and Por fuera, each one untickable, with the stores inside Mercado Libre', async () => {
    const user = userEvent.setup();
    const onForm = vi.fn();
    render(
      <TacticalDatosHolder onForm={onForm} />,
    );
    const tiendas = screen.getByRole('group', { name: 'Tiendas donde aplica' });
    expect(within(tiendas).getAllByRole('checkbox').map((c) => c.getAttribute('aria-label') ?? c.labels[0].textContent)).toEqual([
      'Mercado Libre',
      'Todas las tiendas oficiales',
      'Web (Tienda Nube)',
      'Por fuera',
    ]);
    for (const caja of within(tiendas).getAllByRole('checkbox')) expect(caja).toBeChecked();

    await user.click(within(tiendas).getByLabelText('Por fuera'));
    expect(onForm).toHaveBeenLastCalledWith(expect.objectContaining({ todasTiendas: true, tiendaKeys: ['ml', 'tienda_nube'] }));

    await user.click(within(tiendas).getByLabelText('Todas las tiendas oficiales'));
    const gauss = within(tiendas).getByLabelText('GaussOnline');
    expect(gauss).not.toBeChecked();
    await user.click(gauss);
    expect(onForm).toHaveBeenLastCalledWith(
      expect.objectContaining({ todasTiendas: false, tiendaKeys: ['ml', 'tienda_nube', '57997'] }),
    );

    await user.click(within(tiendas).getByLabelText('Mercado Libre'));
    expect(within(tiendas).queryByLabelText('GaussOnline')).not.toBeInTheDocument();
    expect(within(tiendas).queryByLabelText('Todas las tiendas oficiales')).not.toBeInTheDocument();
    expect(onForm).toHaveBeenLastCalledWith(expect.objectContaining({ tiendaKeys: ['tienda_nube', '57997'] }));
  });

  it('names the cap mode and says when crediting stops, with the first unit cap (S3)', async () => {
    const user = userEvent.setup();
    render(<TacticalDatosConTope />);
    expect(screen.getByText('Un tope para cada tienda o canal')).toBeInTheDocument();
    expect(screen.getByText('100 u. cada una')).toBeInTheDocument();
    await user.click(screen.getByLabelText('Tope compartido entre las tiendas elegidas'));
    expect(screen.getByText('Un solo tope entre todas')).toBeInTheDocument();
    expect(screen.getByText('100 u. en total')).toBeInTheDocument();
    expect(
      screen.getByText('Las ventas de todas suman al mismo tope: cuando se vendan 100 u. en total, deja de acreditar en todas.'),
    ).toBeInTheDocument();
  });

  it('lists the cap of every line, not only the first (S9)', () => {
    const lineas = [
      { label: 'Línea 1 · A-1', valor: '4 u.' },
      { label: 'Línea 2 · B-2', valor: '40 u.' },
    ];
    render(<TacticalDatos form={FORM} onChange={vi.fn()} onTipo={vi.fn()} ejemploTope={4} topesLineas={lineas} alcancePorTienda />);
    const lista = screen.getByRole('list', { name: 'Tope de cada línea' });
    expect(within(lista).getByText('Línea 1 · A-1')).toBeInTheDocument();
    expect(within(lista).getByText('4 u.')).toBeInTheDocument();
    expect(within(lista).getByText('Línea 2 · B-2')).toBeInTheDocument();
    expect(within(lista).getByText('40 u.')).toBeInTheDocument();
  });

  it('caps the texts at what the contract accepts', () => {
    render(<Holder />);
    expect(screen.getByLabelText('Nombre')).toHaveAttribute('maxLength', '200');
    expect(screen.getByLabelText('Referencia de la marca')).toHaveAttribute('maxLength', '200');
    expect(screen.getByLabelText('Nota')).toHaveAttribute('maxLength', '2000');
  });

  it('tells assistive tech which fields are required, not only the hidden asterisk', () => {
    render(<Holder />);
    for (const campo of ['Nombre', 'Marca', 'Desde', 'Hasta']) {
      expect(screen.getByLabelText(campo)).toHaveAttribute('aria-required', 'true');
    }
    expect(screen.getByLabelText('Referencia de la marca')).not.toHaveAttribute('aria-required');
  });

  it('renders with no brands passed', () => {
    render(<TacticalDatos form={FORM} onChange={vi.fn()} onTipo={vi.fn()} />);
    expect(within(screen.getByLabelText('Marca')).getAllByRole('option').map((o) => o.textContent)).toEqual(['Elegí una marca']);
  });

  it('hides the store scope while it is off', () => {
    render(<Holder alcancePorTienda={false} />);
    expect(screen.queryByTestId('tactical-tiendas')).not.toBeInTheDocument();
    expect(screen.queryByText('Un tope para cada tienda o canal')).not.toBeInTheDocument();
  });

  it('shows a renewed store no group covers as its own checked box, which can be unticked', async () => {
    const user = userEvent.setup();
    const onForm = vi.fn();
    render(<Holder inicial={{ todasTiendas: false, tiendaKeys: ['ml', '999', 'fuera'] }} onForm={onForm} alcancePorTienda />);

    const caja = screen.getByRole('checkbox', { name: 'Tienda 999' });
    expect(caja).toBeChecked();
    await user.click(caja);
    expect(onForm).toHaveBeenLastCalledWith(expect.objectContaining({ tiendaKeys: ['ml', 'fuera'] }));
    expect(screen.queryByRole('checkbox', { name: 'Tienda 999' })).not.toBeInTheDocument();
  });

  it('asks the exchange-rate mode only in USD, and the value only for a fixed rate', async () => {
    const user = userEvent.setup();
    const onForm = vi.fn();
    render(<Holder onForm={onForm} />);
    expect(screen.queryByLabelText('Tipo de cambio fijo')).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Tipo de cambio'), 'Fijo');
    await user.type(screen.getByLabelText('Tipo de cambio fijo'), '1.450,5');
    expect(onForm).toHaveBeenLastCalledWith(expect.objectContaining({ tcModo: 'fijo', tipoCambio: '1.450,5' }));
    await user.click(within(screen.getByRole('group', { name: 'Moneda' })).getByRole('button', { name: 'ARS' }));
    expect(screen.queryByLabelText('Tipo de cambio')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Tipo de cambio fijo')).not.toBeInTheDocument();
  });
});

describe('TacticalDescartar', () => {
  it('starts on "Seguir editando", keeps Tab inside, and Escape or a choice answers', async () => {
    const user = userEvent.setup();
    const onSeguir = vi.fn();
    const onDescartar = vi.fn();
    render(<TacticalDescartar onSeguir={onSeguir} onDescartar={onDescartar} />);
    const dialog = screen.getByRole('dialog', { name: '¿Descartar el tactical?' });
    const seguir = within(dialog).getByRole('button', { name: 'Seguir editando' });
    expect(seguir).toHaveFocus();
    await user.tab();
    expect(within(dialog).getByRole('button', { name: 'Descartar' })).toHaveFocus();
    await user.tab();
    expect(seguir).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(onSeguir).toHaveBeenCalledTimes(1);
    await user.click(within(dialog).getByRole('button', { name: 'Descartar' }));
    expect(onDescartar).toHaveBeenCalledTimes(1);
  });
});

describe('TacticalDatos por factura (factura sin fecha S2c)', () => {
  it('shows Por factura instead of the dates when every line is an invoice line', () => {
    render(<TacticalDatos form={{ ...FORM, tipo: 'sell_in' }} onChange={vi.fn()} onTipo={vi.fn()} porFactura />);

    expect(screen.queryByLabelText('Desde')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Hasta')).not.toBeInTheDocument();
    expect(screen.getByText('Por factura')).toBeInTheDocument();
    expect(screen.getByText('Cada factura aplica hasta que se vendan sus unidades.')).toBeInTheDocument();
  });
});
