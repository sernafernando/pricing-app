import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FacetChips from './FacetChips';

// ventas-ml-rediseno PR14.T7/T8 (LISTING R30): live counts that stay
// consistent with the active filter set. The counts come straight from the
// `facets` the backend already returns for THIS axis under the OTHER
// axis's active filter -- this component never recounts client-side. That
// consistency bug was already found and fixed server-side once; the
// contract here is that this component is a pure renderer of whatever
// counts it receives, so it cannot reintroduce a client-side recount.
describe('FacetChips', () => {
  const OPTIONS = ['paid', 'cancelled'];
  const LABELS = { paid: 'Pagada', cancelled: 'Cancelada' };
  const counts = { paid: 3, cancelled: 1 };

  it('renders an "all" chip with the total plus one chip per option with its live count', () => {
    render(
      <FacetChips
        label="Operación"
        options={OPTIONS}
        labels={LABELS}
        counts={counts}
        total={4}
        activeValue=""
        onChange={() => {}}
      />
    );
    expect(screen.getByRole('button', { name: /Todas · 4/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Pagada · 3/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Cancelada · 1/ })).toBeInTheDocument();
  });

  it('names the "all" chip with allLabel when the axis is masculine', () => {
    render(
      <FacetChips label="Tipo" allLabel="Todos" options={OPTIONS} labels={LABELS} counts={counts} total={4} activeValue="" onChange={() => {}} />
    );
    expect(screen.getByRole('button', { name: 'Todos · 4' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('button', { name: /Todas/ })).not.toBeInTheDocument();
  });

  it('puts the "all" chip after the options with allLast', () => {
    render(<FacetChips label="Tipo" allLast options={OPTIONS} labels={LABELS} counts={counts} total={4} activeValue="" onChange={() => {}} />);
    expect(screen.getAllByRole('button').map((chip) => chip.textContent)).toEqual(['Pagada · 3', 'Cancelada · 1', 'Todas · 4']);
  });

  it('renders a count of 0 verbatim instead of hiding the chip or omitting the number', () => {
    render(
      <FacetChips
        label="Operación"
        options={OPTIONS}
        labels={LABELS}
        counts={{ paid: 0, cancelled: 1 }}
        total={1}
        activeValue=""
        onChange={() => {}}
      />
    );
    expect(screen.getByRole('button', { name: /Pagada · 0/ })).toBeInTheDocument();
  });

  it('keeps a 0 chip selectable and shows its optional hint', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <FacetChips
        label="Operación"
        options={OPTIONS}
        labels={LABELS}
        counts={{ paid: 0, cancelled: 1 }}
        hints={{ paid: 'Sin operaciones, pero con filas' }}
        total={1}
        activeValue=""
        onChange={onChange}
      />
    );
    const zero = screen.getByRole('button', { name: /Pagada · 0/ });
    expect(zero).toBeEnabled();
    expect(zero).toHaveAttribute('title', 'Sin operaciones, pero con filas');
    expect(screen.getByRole('button', { name: /Cancelada · 1/ })).not.toHaveAttribute('title');
    await user.click(zero);
    expect(onChange).toHaveBeenCalledWith('paid');
  });

  it('marks the active chip pressed and calls onChange with the toggled value on click', async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <FacetChips
        label="Operación"
        options={OPTIONS}
        labels={LABELS}
        counts={counts}
        total={4}
        activeValue="paid"
        onChange={onChange}
      />
    );
    const activeChip = screen.getByRole('button', { name: /Pagada · 3/ });
    expect(activeChip).toHaveAttribute('aria-pressed', 'true');

    await user.click(activeChip);
    // clicking the already-active chip clears the filter (toggle behavior)
    expect(onChange).toHaveBeenCalledWith('');

    await user.click(screen.getByRole('button', { name: /Cancelada · 1/ }));
    expect(onChange).toHaveBeenCalledWith('cancelled');
  });

  it('never derives its counts from `options.length` or any client-side sum of `counts`', () => {
    // A facet whose backend count disagrees with counting the option list
    // itself is the exact bug this component must not reintroduce.
    render(
      <FacetChips
        label="Operación"
        options={OPTIONS}
        labels={LABELS}
        counts={{ paid: 7, cancelled: 2 }}
        total={999}
        activeValue=""
        onChange={() => {}}
      />
    );
    // total is whatever the backend sent, not sum(counts) (=9)
    expect(screen.getByRole('button', { name: /Todas · 999/ })).toBeInTheDocument();
  });

  it('puts a toned dot before the label of the options that have a tone, and the name stays the same', () => {
    render(
      <FacetChips
        label="Estado"
        options={OPTIONS}
        labels={LABELS}
        counts={counts}
        total={4}
        activeValue=""
        onChange={() => {}}
        tones={{ paid: 'success' }}
      />
    );
    const paid = screen.getByRole('button', { name: /Pagada · 3/ });
    expect(paid.querySelector('[data-tone]')).toHaveAttribute('data-tone', 'success');
    expect(paid.querySelector('[data-tone]')).toHaveAttribute('aria-hidden', 'true');
    expect(screen.getByRole('button', { name: /Cancelada · 1/ }).querySelector('[data-tone]')).toBeNull();
    expect(screen.getByRole('button', { name: /Todas · 4/ }).querySelector('[data-tone]')).toBeNull();
  });

  it('with neither counts nor total it renders no count at all, never a false 0', () => {
    render(<FacetChips label="Tienda" options={OPTIONS} labels={LABELS} counts={null} activeValue="" onChange={() => {}} />);
    expect(screen.getByRole('button', { name: 'Todas' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pagada' })).toBeInTheDocument();
    expect(screen.queryByText('0')).not.toBeInTheDocument();
  });

  it('with counts it still reads 0 for an option they do not name (as every current caller)', () => {
    render(<FacetChips label="Operación" options={OPTIONS} labels={LABELS} counts={{ paid: 3 }} total={3} activeValue="" onChange={() => {}} />);
    expect(screen.getByRole('button', { name: /Cancelada · 0/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Todas · 3/ })).toBeInTheDocument();
  });
});
