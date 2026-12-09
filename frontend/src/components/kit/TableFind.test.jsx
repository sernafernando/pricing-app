import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TableFind from './TableFind';

// The bar is presentational: its state is `useTableFind`'s, given here by hand.
const findOf = (overrides = {}) => ({
  open: true,
  openFind: vi.fn(),
  close: vi.fn(),
  text: '',
  setText: vi.fn(),
  inputRef: { current: null },
  focusTick: 0,
  ctrlF: true,
  status: 'idle',
  total: 0,
  listed: 0,
  position: 0,
  marked: null,
  submit: vi.fn(),
  next: vi.fn(),
  prev: vi.fn(),
  ...overrides,
});

const box = () => screen.getByRole('searchbox', { name: 'Buscar en toda la tabla' });

describe('TableFind (buscar-en-tabla)', () => {
  it('closed: one button that opens it, naming Ctrl+F', async () => {
    const find = findOf({ open: false });
    render(<TableFind find={find} />);

    const button = screen.getByRole('button', { name: /buscar en la tabla/i });
    expect(button).toHaveAttribute('title', expect.stringContaining('Ctrl+F'));
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
    await userEvent.click(button);
    expect(find.openFind).toHaveBeenCalled();
  });

  it('closed, where the page keeps Ctrl+F for itself: the tooltip does not promise it', () => {
    render(<TableFind find={findOf({ open: false, ctrlF: false })} />);

    expect(screen.getByRole('button', { name: /buscar en la tabla/i })).toHaveAttribute('title', 'Buscar en toda la tabla');
  });

  it('open: the box reports what is typed; Enter submits, Shift+Enter backwards, Esc closes', async () => {
    const find = findOf({ text: 'router' });
    render(<TableFind find={find} />);

    await userEvent.type(box(), 's');
    expect(find.setText).toHaveBeenLastCalledWith('routers');
    await userEvent.type(box(), '{Enter}');
    expect(find.submit).toHaveBeenLastCalledWith(false);
    await userEvent.type(box(), '{Shift>}{Enter}{/Shift}');
    expect(find.submit).toHaveBeenLastCalledWith(true);
    await userEvent.type(box(), '{Escape}');
    expect(find.close).toHaveBeenCalled();
  });

  it.each([
    [{ status: 'loading' }, 'Buscando…'],
    [{ status: 'error' }, 'No se pudo buscar'],
    [{ status: 'done', total: 0 }, 'Sin coincidencias'],
    [{ status: 'done', total: 12, listed: 12, position: 1 }, '2 de 12'],
    [{ status: 'done', total: 1234, listed: 500, position: 1 }, '2 de 500 (de 1.234)'],
  ])('the counter says where the find is (%o)', (state, label) => {
    render(<TableFind find={findOf(state)} />);
    expect(screen.getByText(label)).toBeInTheDocument();
  });

  it('says, visibly and in its tooltip, when only the first matches are walked', () => {
    render(<TableFind find={findOf({ status: 'done', total: 900, listed: 500 })} />);
    expect(screen.getByText('1 de 500 (de 900)')).toHaveAttribute('title', expect.stringMatching(/primeras 500/));
  });

  it('its Enter and Esc stay its own: the window shortcuts of the page never see them', async () => {
    const pageKeys = vi.fn();
    window.addEventListener('keydown', pageKeys);
    try {
      render(<TableFind find={findOf({ text: 'epson' })} />);
      await userEvent.type(box(), '{Enter}');
      await userEvent.keyboard('{Escape}');
      expect(pageKeys.mock.calls.map(([event]) => event.key)).toEqual([]);
    } finally {
      window.removeEventListener('keydown', pageKeys);
    }
  });

  it('Esc closes it from the previous / next buttons too', async () => {
    const find = findOf({ status: 'done', total: 3, listed: 3 });
    render(<TableFind find={find} />);

    screen.getByRole('button', { name: 'Coincidencia siguiente' }).focus();
    await userEvent.keyboard('{Escape}');

    expect(find.close).toHaveBeenCalledTimes(1);
  });

  it('previous / next move between matches; off with fewer than two', async () => {
    const find = findOf({ status: 'done', total: 3, listed: 3 });
    const { rerender } = render(<TableFind find={find} />);

    await userEvent.click(screen.getByRole('button', { name: 'Coincidencia siguiente' }));
    await userEvent.click(screen.getByRole('button', { name: 'Coincidencia anterior' }));
    expect(find.next).toHaveBeenCalledTimes(1);
    expect(find.prev).toHaveBeenCalledTimes(1);

    rerender(<TableFind find={findOf({ status: 'done', total: 1, listed: 1 })} />);
    expect(screen.getByRole('button', { name: 'Coincidencia siguiente' })).toBeDisabled();
  });

  it('the close button closes it', async () => {
    const find = findOf();
    render(<TableFind find={find} />);
    await userEvent.click(screen.getByRole('button', { name: 'Cerrar búsqueda' }));
    expect(find.close).toHaveBeenCalled();
  });

  it('each open request (button, Ctrl+F) focuses and selects the box', () => {
    const find = findOf({ text: 'router' });
    const { rerender } = render(<TableFind find={find} />);
    find.inputRef.current = box();
    expect(box()).not.toHaveFocus();

    rerender(<TableFind find={{ ...find, focusTick: 1 }} />);

    expect(box()).toHaveFocus();
  });
});
