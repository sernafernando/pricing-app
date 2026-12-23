/**
 * The ventas por fuera salesperson filter, rebuilt on the Marca filter (metricas-vendedor-scope S1, owner L1: "usá el
 * modelo de marca con multi selección"): ONE button with the count of chosen salespeople, opening a checklist with a
 * search -- the same on Por fuera and Todo. Several salespeople at once (vpf-vendedores-multi L1); `onChange` always
 * gets the list of names ([] = all). Old links keep working: a plain name is a list of one, and a full name stands for
 * the board's option cut to 12 characters.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import VendedorFilter from './VendedorFilter';

const OPTIONS = ['Vendedor Dos', 'Vendedora Uno', 'Vendedora Tres', 'Vendedor Cuatro', 'Vendedora Cinco'];
const COUNTS = { 'Vendedora Uno': 96, 'Vendedor Dos': 31, 'Vendedora Tres': 14, 'Vendedor Cuatro': 8, 'Vendedora Cinco': 3 };

const renderFilter = (props = {}) => {
  const onChange = vi.fn();
  render(<VendedorFilter options={OPTIONS} counts={COUNTS} value={[]} onChange={onChange} {...props} />);
  return onChange;
};
const boton = () => screen.getByRole('button', { name: /^Vendedor: / });
const labels = () => screen.getAllByRole('checkbox').map((box) => box.closest('label').textContent);
const checked = () =>
  screen
    .getAllByRole('checkbox')
    .filter((box) => box.checked)
    .map((box) => box.closest('label').textContent);

describe('VendedorFilter: one button like the Marca filter', () => {
  it('is a single button (no chips, no "Todos"/"Otro") that opens every salesperson with their documents', async () => {
    renderFilter();
    expect(screen.queryByRole('group', { name: 'Vendedores' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Otro' })).toBeNull();
    expect(boton()).toHaveAccessibleName('Vendedor: Todos los vendedores');
    expect(boton()).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(boton());
    expect(screen.getByRole('heading', { name: 'Vendedores' })).toBeInTheDocument();
    expect(labels()).toEqual([
      'Vendedor Dos · 31',
      'Vendedora Uno · 96',
      'Vendedora Tres · 14',
      'Vendedor Cuatro · 8',
      'Vendedora Cinco · 3',
    ]);
  });

  it('ticks several salespeople and shows how many are chosen in a badge', async () => {
    const onChange = renderFilter({ value: ['Vendedora Uno'] });
    expect(boton()).toHaveAccessibleName('Vendedor: Vendedora Uno');
    expect(boton()).toHaveTextContent('Vendedor1');
    await userEvent.click(boton());
    await userEvent.click(screen.getByRole('checkbox', { name: 'Vendedor Dos · 31' }));
    expect(onChange).toHaveBeenLastCalledWith(['Vendedora Uno', 'Vendedor Dos']);
    await userEvent.click(screen.getByRole('checkbox', { name: 'Vendedora Uno · 96' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it('names how many are chosen, and "Limpiar filtros (n)" clears them', async () => {
    const onChange = renderFilter({ value: ['Vendedora Uno', 'Vendedor Dos'] });
    expect(boton()).toHaveAccessibleName('Vendedor: 2 vendedores');
    await userEvent.click(boton());
    expect(checked()).toEqual(['Vendedor Dos · 31', 'Vendedora Uno · 96']);
    await userEvent.click(screen.getByRole('button', { name: 'Limpiar filtros (2)' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it('searches by name with the Marca search: focused on open, cleared with its ✕', async () => {
    renderFilter();
    await userEvent.click(boton());
    const search = screen.getByPlaceholderText('Buscar vendedor...');
    expect(search).toHaveFocus();
    await userEvent.type(search, 'cinco');
    expect(labels()).toEqual(['Vendedora Cinco · 3']);
    await userEvent.click(screen.getByRole('button', { name: 'Limpiar búsqueda' }));
    expect(labels()).toHaveLength(OPTIONS.length);
  });

  it('closes on Escape and on a click outside', async () => {
    renderFilter();
    await userEvent.click(boton());
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('heading', { name: 'Vendedores' })).toBeNull();
    await userEvent.click(boton());
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole('heading', { name: 'Vendedores' })).toBeNull();
  });

  it('without counts the names show alone', async () => {
    renderFilter({ counts: undefined });
    await userEvent.click(boton());
    expect(labels()).toEqual(OPTIONS);
  });
});

describe('VendedorFilter with salespeople from a link (old URLs keep working)', () => {
  it('a plain name (an old link) works like a list of one', async () => {
    renderFilter({ value: 'Vendedor Dos' });
    expect(boton()).toHaveAccessibleName('Vendedor: Vendedor Dos');
    await userEvent.click(boton());
    expect(checked()).toEqual(['Vendedor Dos · 31']);
  });

  it('a salesperson the period does not list stays listed first, ticked', async () => {
    renderFilter({ value: ['Vendedora Seis'] });
    await userEvent.click(boton());
    expect(labels()[0]).toBe('Vendedora Seis');
    expect(checked()).toEqual(['Vendedora Seis']);
  });
});

describe('VendedorFilter with the full name of a salesperson the board lists cut to 12 characters', () => {
  // GBP prints the salesperson cut to 12 characters on documents (the board's options); an upload's "Ver métricas"
  // link carries the report header's full name.
  const CORTADOS = ['Carla Ejempl', 'Vendedor Dos'];

  it('the cut option is ticked, and unticking it takes out the full name the link carried', async () => {
    const onChange = vi.fn();
    render(<VendedorFilter options={CORTADOS} value={['Carla Ejemplo']} onChange={onChange} />);
    await userEvent.click(screen.getByRole('button', { name: 'Vendedor: Carla Ejempl' }));
    expect(checked()).toEqual(['Carla Ejempl']);
    await userEvent.click(screen.getByRole('checkbox', { name: 'Carla Ejempl' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it('a shorter name that only shares a prefix stays its own choice, listed and ticked', async () => {
    render(<VendedorFilter options={CORTADOS} value={['Carla']} onChange={() => {}} />);
    await userEvent.click(screen.getByRole('button', { name: 'Vendedor: Carla' }));
    expect(checked()).toEqual(['Carla']);
  });
});
