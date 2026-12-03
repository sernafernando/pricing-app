/**
 * The ventas por fuera salesperson filter: "Todos", the top salespeople by documents as chips with their counts
 * (`facets.vendedor_documentos`, vpf-metricas-canal-fe C5), the rest in "Otro"; several salespeople at once
 * (vpf-vendedores-multi L1): each chip adds or removes its salesperson, and "Otro" (and Todo's one button) is a
 * checklist like the Marca filter. `onChange` always gets the list of names ([] = Todos).
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import VendedorFilter from './VendedorFilter';

const OPTIONS = ['Vendedor Dos', 'Vendedora Uno', 'Vendedora Tres', 'Vendedor Cuatro', 'Vendedora Cinco'];
const COUNTS = { 'Vendedora Uno': 96, 'Vendedor Dos': 31, 'Vendedora Tres': 14, 'Vendedor Cuatro': 8, 'Vendedora Cinco': 3 };
const chips = (props = {}) => {
  const onChange = vi.fn();
  render(<VendedorFilter options={OPTIONS} counts={COUNTS} value={[]} onChange={onChange} variant="chips" {...props} />);
  return onChange;
};
const group = () => screen.getByRole('group', { name: 'Vendedores' });
const chipNames = () =>
  within(group())
    .getAllByRole('button')
    .filter((b) => b.hasAttribute('aria-pressed'))
    .map((b) => b.textContent);
const checked = () =>
  screen
    .getAllByRole('checkbox')
    .filter((box) => box.checked)
    .map((box) => box.closest('label').textContent);

describe('VendedorFilter chips (Por fuera)', () => {
  it('shows "Todos" and the top 3 salespeople by documents with their counts, the rest in "Otro"', async () => {
    chips();
    expect(chipNames()).toEqual(['Todos', 'Vendedora Uno · 96', 'Vendedor Dos · 31', 'Vendedora Tres · 14']);
    await userEvent.click(screen.getByRole('button', { name: 'Otro' }));
    expect(screen.getAllByRole('checkbox').map((box) => box.closest('label').textContent)).toEqual([
      'Vendedor Cuatro · 8',
      'Vendedora Cinco · 3',
    ]);
  });

  it('a chip adds its salesperson to the chosen ones, pressing it again takes it out, "Todos" clears', async () => {
    const onChange = chips({ value: ['Vendedora Uno'] });
    await userEvent.click(screen.getByRole('button', { name: 'Vendedor Dos · 31' }));
    expect(onChange).toHaveBeenLastCalledWith(['Vendedora Uno', 'Vendedor Dos']);
    await userEvent.click(screen.getByRole('button', { name: 'Vendedora Uno · 96' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
    await userEvent.click(screen.getByRole('button', { name: 'Todos' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it('"Otro" ticks several salespeople, searched by name', async () => {
    const onChange = chips({ value: ['Vendedor Dos'] });
    await userEvent.click(screen.getByRole('button', { name: 'Otro' }));
    await userEvent.type(screen.getByPlaceholderText('Buscar vendedor...'), 'cinco');
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
    await userEvent.click(screen.getByRole('checkbox', { name: 'Vendedora Cinco · 3' }));
    expect(onChange).toHaveBeenLastCalledWith(['Vendedor Dos', 'Vendedora Cinco']);
  });

  it('a salesperson chosen from "Otro" joins the chips, pressed', () => {
    chips({ value: ['Vendedora Cinco'] });
    expect(screen.getByRole('button', { name: 'Vendedora Cinco · 3' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Todos' })).toHaveAttribute('aria-pressed', 'false');
  });

  it("without counts, the first salespeople in the board's order are the chips (no count shown)", () => {
    chips({ counts: undefined });
    expect(chipNames()).toEqual(['Todos', 'Vendedor Dos', 'Vendedora Uno', 'Vendedora Tres']);
  });
});

describe('VendedorFilter select (Todo): one button with the checklist', () => {
  it('lists every salesperson and says how many are chosen', async () => {
    const onChange = vi.fn();
    render(<VendedorFilter options={OPTIONS} value={['Vendedora Uno', 'Vendedor Dos']} onChange={onChange} />);
    expect(screen.queryByRole('group', { name: 'Vendedores' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Vendedor: 2 vendedores' }));
    expect(screen.getAllByRole('checkbox')).toHaveLength(OPTIONS.length);
    expect(checked()).toEqual(['Vendedor Dos', 'Vendedora Uno']);
    await userEvent.click(screen.getByRole('checkbox', { name: 'Vendedor Dos' }));
    expect(onChange).toHaveBeenLastCalledWith(['Vendedora Uno']);
    await userEvent.click(screen.getByRole('button', { name: 'Limpiar (2)' }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it('names "Todos los vendedores" or the one chosen', () => {
    const { rerender } = render(<VendedorFilter options={OPTIONS} value={[]} onChange={() => {}} />);
    expect(screen.getByRole('button', { name: 'Vendedor: Todos los vendedores' })).toBeInTheDocument();
    rerender(<VendedorFilter options={OPTIONS} value={['Vendedor Dos']} onChange={() => {}} />);
    expect(screen.getByRole('button', { name: 'Vendedor: Vendedor Dos' })).toBeInTheDocument();
  });
});

describe('VendedorFilter with several salespeople from a link (a load that imported more than one)', () => {
  it('chips: every chosen salesperson is a pressed chip and "Todos" is not pressed', () => {
    chips({ value: ['Vendedora Cinco', 'Vendedor Cuatro'] });
    expect(within(group()).getByRole('button', { name: /^Todos$/ })).toHaveAttribute('aria-pressed', 'false');
    expect(within(group()).getByRole('button', { name: /Vendedora Cinco/ })).toHaveAttribute('aria-pressed', 'true');
    expect(within(group()).getByRole('button', { name: /Vendedor Cuatro/ })).toHaveAttribute('aria-pressed', 'true');
  });

  it('a plain name (an old link) works like a list of one', () => {
    chips({ value: 'Vendedor Dos' });
    expect(screen.getByRole('button', { name: /Vendedor Dos/ })).toHaveAttribute('aria-pressed', 'true');
  });
});

describe('VendedorFilter with the full name of a salesperson the board lists cut to 12 characters', () => {
  // GBP prints the salesperson cut to 12 characters on documents (the board's options); an upload's "Ver métricas"
  // link carries the report header's full name.
  const CORTADOS = ['Carla Ejempl', 'Vendedor Dos'];

  it('chips: the cut option is the pressed chip, with no second chip for the full name', () => {
    render(<VendedorFilter options={CORTADOS} value={['Carla Ejemplo']} onChange={() => {}} variant="chips" />);
    expect(chipNames()).toEqual(['Todos', 'Carla Ejempl', 'Vendedor Dos']);
    expect(within(group()).getByRole('button', { name: 'Carla Ejempl' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('select: the cut option is ticked, and pressing it takes out the full name the link carried', async () => {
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
