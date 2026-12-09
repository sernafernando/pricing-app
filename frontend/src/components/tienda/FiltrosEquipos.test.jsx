import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FiltrosEquipos from './FiltrosEquipos';

const FACETAS = [
  {
    campo: 'cpu_marca', grupo: 'Procesador', etiqueta: 'Marca',
    opciones: [{ valor: 'AMD', cantidad: 1, seleccionado: false }, { valor: 'Intel', cantidad: 4, seleccionado: true }],
  },
  {
    campo: 'cpu_modelo', grupo: 'Procesador', etiqueta: 'Modelo',
    opciones: [
      { valor: 'i5-13420H', cantidad: 3, seleccionado: false },
      { valor: 'R5-7535HS', cantidad: 0, seleccionado: false },
      { valor: 'i7-1355U', cantidad: 0, seleccionado: true },
    ],
  },
  {
    campo: 'gpu_marca', grupo: 'Placa de video', etiqueta: 'Marca',
    opciones: [{ valor: 'NVIDIA', cantidad: 0, seleccionado: false }],
  },
  {
    campo: 'ram_gb', grupo: 'Memoria', etiqueta: 'Capacidad',
    opciones: [{ valor: 8, cantidad: 3, seleccionado: false }, { valor: 16, cantidad: 2, seleccionado: false }],
  },
];
const UNIDADES = { ram_gb: 'GB' };

function setup(props = {}) {
  const onToggle = vi.fn();
  const onConStock = vi.fn();
  const onLimpiar = vi.fn();
  render(
    <FiltrosEquipos
      facetas={FACETAS} unidades={UNIDADES} conStock={false}
      onToggle={onToggle} onConStock={onConStock} onLimpiar={onLimpiar} {...props}
    />,
  );
  return { onToggle, onConStock, onLimpiar };
}

describe('FiltrosEquipos', () => {
  it('has one filter per component, saying how many values are picked', () => {
    setup();

    expect(screen.getByRole('button', { name: /Procesador.*2/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Memoria$/ })).toBeInTheDocument();
  });

  it('opens a component with its fields in cascade order and a count per option', async () => {
    setup();
    await userEvent.click(screen.getByRole('button', { name: /Procesador/ }));

    const panel = screen.getByRole('group', { name: 'Procesador' });
    const campos = within(panel).getAllByRole('heading').map((h) => h.textContent);
    expect(campos).toEqual(['Marca', 'Modelo']);
    expect(within(panel).getByRole('checkbox', { name: 'Intel (4)' })).toBeChecked();
    expect(within(panel).getByRole('checkbox', { name: 'AMD (1)' })).not.toBeChecked();
  });

  it('hides the values no product has with the other filters, unless picked (the cascade)', async () => {
    setup();
    await userEvent.click(screen.getByRole('button', { name: /Procesador/ }));
    const panel = screen.getByRole('group', { name: 'Procesador' });

    expect(within(panel).queryByRole('checkbox', { name: /R5-7535HS/ })).not.toBeInTheDocument();
    expect(within(panel).getByRole('checkbox', { name: 'i7-1355U (0)' })).toBeChecked();
    // A component left with no value to offer has no button.
    expect(screen.queryByRole('button', { name: /Placa de video/ })).not.toBeInTheDocument();
  });

  it('a click on an option toggles that value', async () => {
    const { onToggle } = setup();
    await userEvent.click(screen.getByRole('button', { name: /Memoria/ }));
    await userEvent.click(screen.getByRole('checkbox', { name: '16 GB (2)' }));

    expect(onToggle).toHaveBeenCalledWith('ram_gb', 16);
  });

  it('Esc closes the open popover without reaching Tienda\'s own Esc (panel, navigation)', async () => {
    setup();
    const tienda = vi.fn();
    window.addEventListener('keydown', tienda);
    await userEvent.click(screen.getByRole('button', { name: /Procesador/ }));
    await userEvent.keyboard('{Escape}');

    expect(screen.queryByRole('group', { name: 'Procesador' })).not.toBeInTheDocument();
    expect(tienda).not.toHaveBeenCalled();
    window.removeEventListener('keydown', tienda);
  });

  it('has the stock filter and clears every filter', async () => {
    const { onConStock, onLimpiar } = setup();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Con stock' }));
    await userEvent.click(screen.getByRole('button', { name: 'Limpiar filtros' }));

    expect(onConStock).toHaveBeenCalledWith(true);
    expect(onLimpiar).toHaveBeenCalled();
  });
});
