/**
 * SelectorPersonas: the shared people picker (the Marcas filter's pattern). People are ticked one by one, the search
 * narrows the list by name (accents and case ignored) without touching the selection, "Limpiar" empties it. Invented
 * names.
 */
import { describe, it, expect, vi } from 'vitest';
import { useState } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import SelectorPersonas from './SelectorPersonas';

const PERSONAS = [
  { usuario_id: 5, nombre: 'Ana Gómez' },
  { usuario_id: 9, nombre: 'Carla Méndez' },
  { usuario_id: 12, nombre: 'Diego Ruiz' },
];

function Controlado({ inicial = [], onChange = () => {}, ...props }) {
  const [seleccion, setSeleccion] = useState(() => new Set(inicial));
  return (
    <SelectorPersonas
      titulo="Personas"
      personas={PERSONAS}
      seleccionados={seleccion}
      onChange={(siguiente) => {
        setSeleccion(siguiente);
        onChange(siguiente);
      }}
      {...props}
    />
  );
}

const grupo = () => screen.getByRole('group', { name: 'Personas' });

describe('SelectorPersonas', () => {
  it('ticks and unticks people one by one, answering a new Set each time', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Controlado onChange={onChange} />);

    await user.click(within(grupo()).getByLabelText('Carla Méndez'));
    expect(onChange).toHaveBeenLastCalledWith(new Set([9]));
    await user.click(within(grupo()).getByLabelText('Ana Gómez'));
    expect(onChange).toHaveBeenLastCalledWith(new Set([9, 5]));
    await user.click(within(grupo()).getByLabelText('Carla Méndez'));
    expect(onChange).toHaveBeenLastCalledWith(new Set([5]));
    expect(within(grupo()).getByLabelText('Ana Gómez')).toBeChecked();
  });

  it('narrows by name ignoring accents and case, keeping who was already chosen', async () => {
    const user = userEvent.setup();
    render(<Controlado inicial={[5]} />);
    const buscar = within(grupo()).getByPlaceholderText('Buscar persona...');
    expect(buscar).not.toHaveFocus();

    await user.type(buscar, 'MENDEZ');
    expect(within(grupo()).getByLabelText('Carla Méndez')).toBeInTheDocument();
    expect(within(grupo()).queryByLabelText('Ana Gómez')).not.toBeInTheDocument();
    await user.click(within(grupo()).getByLabelText('Carla Méndez'));

    await user.clear(buscar);
    await user.type(buscar, 'zzz');
    expect(within(grupo()).getByText('Nadie coincide con la búsqueda.')).toBeInTheDocument();
    await user.click(within(grupo()).getByRole('button', { name: 'Limpiar búsqueda' }));
    expect(within(grupo()).getByLabelText('Ana Gómez')).toBeChecked();
    expect(within(grupo()).getByLabelText('Carla Méndez')).toBeChecked();
    expect(within(grupo()).getByLabelText('Diego Ruiz')).not.toBeChecked();
  });

  it('"Limpiar (n)" appears only with people chosen and empties the selection', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<Controlado inicial={[5, 12]} onChange={onChange} />);

    await user.click(within(grupo()).getByRole('button', { name: 'Limpiar (2)' }));

    expect(onChange).toHaveBeenLastCalledWith(new Set());
    expect(within(grupo()).queryByRole('button', { name: /^Limpiar \(/ })).not.toBeInTheDocument();
  });

  it('disabled freezes every checkbox', () => {
    render(<Controlado inicial={[5]} disabled />);

    for (const casilla of within(grupo()).getAllByRole('checkbox')) expect(casilla).toBeDisabled();
    expect(within(grupo()).getByRole('button', { name: 'Limpiar (1)' })).toBeDisabled();
  });

  it('says so when there is nobody to choose', () => {
    render(<SelectorPersonas titulo="Personas" personas={[]} seleccionados={new Set()} onChange={() => {}} />);

    expect(within(grupo()).getByText('No hay personas para elegir.')).toBeInTheDocument();
  });
});
