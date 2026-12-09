import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import PresenceFilters from './PresenceFilters';
import { activePresenceChips, EMPTY_PRESENCE_FILTERS } from './presenceFilters';

const filters = (overrides = {}) => ({ ...EMPTY_PRESENCE_FILTERS, ...overrides });

describe('presenceFilters', () => {
  it("clears every presence key (Productos' URL keys)", () => {
    expect(EMPTY_PRESENCE_FILTERS).toEqual({
      rebate: '',
      oferta: '',
      webtransf: '',
      tiendanube: '',
      outofcards: '',
      precio: '',
      nuevos: '',
      ingreso: '',
      ingreso_dias: '',
      estado_mla: '',
      mkclasica: '',
      mkrebate: '',
      mkoferta: '',
      mkwebtransf: '',
    });
  });

  it('gives one chip per active toggle, labelled the way Productos labels the value, that clears it', () => {
    expect(activePresenceChips(filters({ rebate: 'sin_rebate', outofcards: 'con_out_of_cards' }))).toEqual([
      { id: 'rebate', label: 'Rebate: Sin Rebate', remove: { rebate: '' } },
      { id: 'outofcards', label: 'Out of Cards: Marcados', remove: { outofcards: '' } },
    ]);
    expect(activePresenceChips(filters({ estado_mla: 'pausada' }))).toEqual([
      { id: 'estado_mla', label: 'Estado MLA: Pausadas', remove: { estado_mla: '' } },
    ]);
    expect(activePresenceChips(filters({ estado_mla: 'activa' }))).toEqual([
      { id: 'estado_mla', label: 'Estado MLA: Activas', remove: { estado_mla: '' } },
    ]);
    expect(activePresenceChips(filters())).toEqual([]);
  });
});

const openPanel = () => userEvent.click(screen.getByRole('button', { name: /Filtros de presencia/ }));

describe('PresenceFilters', () => {
  it('keeps the toggles behind one button, as Productos keeps them behind "Filtros Avanzados"', async () => {
    render(<PresenceFilters filters={filters()} setFilters={vi.fn()} />);
    const button = screen.getByRole('button', { name: /Filtros de presencia/ });
    expect(button).toHaveTextContent('Presencia');
    expect(button).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    await openPanel();
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getAllByRole('combobox')).toHaveLength(10);
  });

  it("adds Productos' four markup selects only for a user who may see margins (P6b)", async () => {
    const { unmount } = render(<PresenceFilters filters={filters()} setFilters={vi.fn()} canSeeMargin />);
    await openPanel();
    const options = (name) => [...screen.getByRole('combobox', { name }).options].map((o) => o.textContent);
    for (const name of ['Markup Clásica', 'Markup Rebate', 'Markup Oferta', 'Markup Web Transf.']) {
      expect(options(name)).toEqual(['Todos', 'Positivo', 'Negativo']);
    }
    unmount();
    render(<PresenceFilters filters={filters()} setFilters={vi.fn()} />);
    await openPanel();
    expect(screen.queryByRole('combobox', { name: 'Markup Clásica' })).not.toBeInTheDocument();
  });

  it('closes the panel on Escape and on a click outside it', async () => {
    render(
      <>
        <PresenceFilters filters={filters()} setFilters={vi.fn()} />
        <p>afuera</p>
      </>,
    );
    await openPanel();
    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    await openPanel();
    await userEvent.click(screen.getByText('afuera'));
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });

  it('the button counts the active toggles', () => {
    render(<PresenceFilters filters={filters({ rebate: 'con_rebate', oferta: 'sin_oferta' })} setFilters={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Filtros de presencia (2 activos)' })).toBeInTheDocument();
  });

  it("offers Productos' toggles with Productos' options", async () => {
    render(<PresenceFilters filters={filters()} setFilters={vi.fn()} />);
    await openPanel();
    const options = (name) => [...screen.getByRole('combobox', { name }).options].map((o) => o.textContent);
    expect(options('Rebate')).toEqual(['Todos', 'Con Rebate', 'Sin Rebate']);
    expect(options('Mejor Oferta')).toEqual(['Todos', 'Con Oferta', 'Sin Oferta']);
    expect(options('Web Transferencia')).toEqual(['Todos', 'Con Web Transf.', 'Sin Web Transf.']);
    expect(options('Tienda Nube')).toEqual(['Todos', 'Con Descuento', 'Sin Descuento', 'No Publicado']);
    expect(options('Out of Cards')).toEqual(['Todos', 'Marcados', 'No Marcados']);
    expect(options('Precio')).toEqual(['Todos', 'Con precio', 'Sin precio']);
    expect(options('Altas en el ERP')).toEqual(['Todos', 'Últimos 7 días']);
    expect(options('Ingresos')).toEqual(['Todos', 'Nuevos ingresos', 'Reingresos']);
    expect(options('Período de ingresos')).toEqual(['7 días', '15 días', '30 días', '60 días', '90 días']);
    expect(options('Estado MLA')).toEqual(['Todos', 'Activas', 'Pausadas']);
  });

  it('writes the picked value to the URL and "Todos" clears it', async () => {
    const setFilters = vi.fn();
    render(<PresenceFilters filters={filters({ oferta: 'con_oferta' })} setFilters={setFilters} />);
    await openPanel();
    expect(screen.getByRole('combobox', { name: 'Mejor Oferta' })).toHaveValue('con_oferta');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Tienda Nube' }), 'no_publicado');
    expect(setFilters).toHaveBeenLastCalledWith({ tiendanube: 'no_publicado' });
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Mejor Oferta' }), 'todos');
    expect(setFilters).toHaveBeenLastCalledWith({ oferta: '' });
  });

  it('shows a removable chip per active toggle and a control that clears them all', async () => {
    const setFilters = vi.fn();
    render(<PresenceFilters filters={filters({ webtransf: 'con_web_transf', tiendanube: 'sin_descuento' })} setFilters={setFilters} />);
    await userEvent.click(screen.getByRole('button', { name: 'Quitar Web Transferencia: Con Web Transf.' }));
    expect(setFilters).toHaveBeenLastCalledWith({ webtransf: '' });
    expect(screen.getByRole('button', { name: 'Quitar Tienda Nube: Sin Descuento' })).toBeInTheDocument();
    const limpiar = screen.getByRole('button', { name: /Limpiar presencia/ });
    expect(limpiar.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    await userEvent.click(limpiar);
    expect(setFilters).toHaveBeenLastCalledWith(EMPTY_PRESENCE_FILTERS);
  });

  it('uses no emoji: the toggles that carry an icon draw a lucide one, hidden from assistive tech', async () => {
    const { container } = render(
      <PresenceFilters filters={filters({ tiendanube: 'no_publicado', rebate: 'con_rebate' })} setFilters={vi.fn()} />,
    );
    await openPanel();
    expect(container.textContent).not.toMatch(/\p{Extended_Pictographic}/u);
    const icons = container.querySelectorAll('label svg');
    expect(icons).toHaveLength(6); // Rebate, Web Transferencia, Tienda Nube, Altas en el ERP, Ingresos, Estado MLA
    icons.forEach((icon) => expect(icon).toHaveAttribute('aria-hidden', 'true'));
  });

  it('shows no chips while no toggle is active', () => {
    render(<PresenceFilters filters={filters()} setFilters={vi.fn()} />);
    expect(screen.queryByRole('list', { name: 'Filtros de presencia activos' })).not.toBeInTheDocument();
  });
});

describe('PresenceFilters — Ingresos (nuevos ingresos / reingresos)', () => {
  it('chips the type with its period, and the chip clears both', () => {
    expect(activePresenceChips(filters({ ingreso: 'nuevos' }))).toEqual([
      { id: 'ingreso', label: 'Ingresos: Nuevos ingresos (7 días)', remove: { ingreso: '', ingreso_dias: '' } },
    ]);
    expect(activePresenceChips(filters({ ingreso: 'reingresos', ingreso_dias: '30' }))).toEqual([
      { id: 'ingreso', label: 'Ingresos: Reingresos (30 días)', remove: { ingreso: '', ingreso_dias: '' } },
    ]);
    // The period alone is no filter, so no chip.
    expect(activePresenceChips(filters({ ingreso_dias: '30' }))).toEqual([]);
  });

  it('labels the old ERP-creation select "Altas en el ERP"', () => {
    expect(activePresenceChips(filters({ nuevos: 'ultimos_7_dias' }))).toEqual([
      { id: 'nuevos', label: 'Altas en el ERP: Últimos 7 días', remove: { nuevos: '' } },
    ]);
  });

  it('writes the type and the period to the URL; 7 days is the default and is not written', async () => {
    const setFilters = vi.fn();
    render(<PresenceFilters filters={filters({ ingreso: 'nuevos', ingreso_dias: '30' })} setFilters={setFilters} />);
    await openPanel();
    expect(screen.getByRole('combobox', { name: 'Período de ingresos' })).toHaveValue('30');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Ingresos' }), 'reingresos');
    expect(setFilters).toHaveBeenLastCalledWith({ ingreso: 'reingresos' });
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Período de ingresos' }), '60');
    expect(setFilters).toHaveBeenLastCalledWith({ ingreso_dias: '60' });
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Período de ingresos' }), '7');
    expect(setFilters).toHaveBeenLastCalledWith({ ingreso_dias: '' });
  });

  it('shows 7 days when no period is set', async () => {
    render(<PresenceFilters filters={filters()} setFilters={vi.fn()} />);
    await openPanel();
    expect(screen.getByRole('combobox', { name: 'Período de ingresos' })).toHaveValue('7');
  });
});
