import { describe, it, expect, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { useFindNavigation, useTableFind } from './useTableFind';

const MATCHES = {
  total: 3,
  matches: [
    { index: 4, key: 'A' },
    { index: 60, key: 'B' },
    { index: 130, key: 'C' },
  ],
};

const setup = (fetchMatches, resetKey = 'q1') =>
  renderHook((props) => useTableFind(props), { initialProps: { fetchMatches, resetKey } });

async function search(result, text, backwards = false) {
  act(() => result.current.setText(text));
  await act(async () => {
    await result.current.submit(backwards);
  });
}

describe('useTableFind (buscar-en-tabla)', () => {
  it('asks the whole table for the text and marks the first match', async () => {
    const fetchMatches = vi.fn().mockResolvedValue(MATCHES);
    const { result } = setup(fetchMatches);

    await search(result, ' router ');

    expect(fetchMatches).toHaveBeenCalledWith('router');
    expect(result.current.status).toBe('done');
    expect(result.current.total).toBe(3);
    expect(result.current.marked).toMatchObject({ index: 4, key: 'A' });
  });

  it('the same text again moves to the next match, backwards to the previous one, both wrapping around', async () => {
    const fetchMatches = vi.fn().mockResolvedValue(MATCHES);
    const { result } = setup(fetchMatches);
    await search(result, 'router');

    await search(result, 'router');
    expect(result.current.marked).toMatchObject({ index: 60, key: 'B' });
    await search(result, 'router', true);
    await search(result, 'router', true);
    expect(result.current.marked).toMatchObject({ index: 130, key: 'C' });
    act(() => result.current.next());
    expect(result.current.position).toBe(0);
    act(() => result.current.prev());
    expect(result.current.position).toBe(2);

    expect(fetchMatches).toHaveBeenCalledTimes(1);
  });

  it('a new text, or a new list (filters, sort), asks again', async () => {
    const fetchMatches = vi.fn().mockResolvedValue(MATCHES);
    const { result, rerender } = setup(fetchMatches);
    await search(result, 'router');

    rerender({ fetchMatches, resetKey: 'q2' });
    expect(result.current.status).toBe('idle');
    expect(result.current.marked).toBeNull();
    await search(result, 'router');
    await search(result, 'routers');

    expect(fetchMatches.mock.calls).toEqual([['router'], ['router'], ['routers']]);
  });

  it('no match, an error or a blank text mark nothing', async () => {
    const fetchMatches = vi.fn().mockResolvedValueOnce({ total: 0, matches: [] }).mockRejectedValueOnce(new Error('x'));
    const { result } = setup(fetchMatches);

    await search(result, 'zzz');
    expect([result.current.status, result.current.total, result.current.marked]).toEqual(['done', 0, null]);
    await search(result, 'yyy');
    expect([result.current.status, result.current.marked]).toEqual(['error', null]);
    await search(result, '   ');
    expect(fetchMatches).toHaveBeenCalledTimes(2);
  });

  it('an answer that arrives after a newer search or a close is dropped', async () => {
    let answer;
    const fetchMatches = vi.fn(() => new Promise((resolve) => (answer = resolve)));
    const { result } = setup(fetchMatches);
    act(() => result.current.setText('router'));
    act(() => {
      result.current.submit();
    });
    act(() => result.current.close());

    await act(async () => answer(MATCHES));

    expect(result.current.marked).toBeNull();
    expect(result.current.open).toBe(false);
  });

  it('Ctrl+F opens it and asks to focus; a second Ctrl+F in its box is left to the browser', () => {
    const { result } = setup(vi.fn());
    const input = document.createElement('input');
    document.body.appendChild(input);
    result.current.inputRef.current = input;

    const first = new KeyboardEvent('keydown', { key: 'f', ctrlKey: true, cancelable: true });
    act(() => {
      window.dispatchEvent(first);
    });
    expect(first.defaultPrevented).toBe(true);
    expect(result.current.open).toBe(true);
    expect(result.current.focusTick).toBe(1);

    input.focus();
    const second = new KeyboardEvent('keydown', { key: 'F', metaKey: true, cancelable: true });
    act(() => {
      window.dispatchEvent(second);
    });
    expect(second.defaultPrevented).toBe(false);
    input.remove();
  });

  it.each(['modal-overlay-tesla', 'modal-overlay', 'shortcuts-modal-overlay'])(
    'with a dialog open (.%s) Ctrl+F stays the browser\'s: the find never opens behind it',
    (overlayClass) => {
      const { result } = setup(vi.fn());
      const overlay = document.createElement('div');
      overlay.className = overlayClass;
      document.body.appendChild(overlay);

      const event = new KeyboardEvent('keydown', { key: 'f', ctrlKey: true, cancelable: true });
      act(() => {
        window.dispatchEvent(event);
      });

      expect(event.defaultPrevented).toBe(false);
      expect(result.current.open).toBe(false);
      overlay.remove();
    },
  );

  it('disabled, Ctrl+F stays the browser\'s', () => {
    const { result } = renderHook(() => useTableFind({ fetchMatches: vi.fn(), resetKey: 'q', enabled: false }));
    const event = new KeyboardEvent('keydown', { key: 'f', ctrlKey: true, cancelable: true });
    act(() => {
      window.dispatchEvent(event);
    });
    expect(event.defaultPrevented).toBe(false);
    expect(result.current.open).toBe(false);
    expect(result.current.ctrlF).toBe(false);
  });

  it('says whether it takes Ctrl+F, so the bar names the shortcut only when it works', () => {
    const { result } = renderHook(() => useTableFind({ fetchMatches: vi.fn(), resetKey: 'q' }));
    expect(result.current.ctrlF).toBe(true);
  });

  it('closing drops the mark', async () => {
    const { result } = setup(vi.fn().mockResolvedValue(MATCHES));
    act(() => result.current.openFind());
    await search(result, 'router');

    act(() => result.current.close());

    await waitFor(() => expect(result.current.marked).toBeNull());
    expect(result.current.open).toBe(false);
  });
});

describe('useFindNavigation', () => {
  it('a paged list goes to the page that holds the match, and only when the match moves', () => {
    const setOffset = vi.fn();
    const { rerender } = renderHook((props) => useFindNavigation(props), {
      initialProps: { marked: { index: 130, key: 'C' }, offset: 0, pageSize: 50, setOffset },
    });
    expect(setOffset).toHaveBeenCalledWith(100);

    setOffset.mockClear();
    rerender({ marked: { index: 130, key: 'C' }, offset: 0, pageSize: 50, setOffset }); // the user paged away by hand
    rerender({ marked: { index: 120, key: 'X' }, offset: 100, pageSize: 50, setOffset });
    expect(setOffset).not.toHaveBeenCalled();
  });

  it('a list loaded in parts ("Todos") asks the next part until the match is loaded', () => {
    const loadMore = vi.fn();
    const { rerender } = renderHook((props) => useFindNavigation(props), {
      initialProps: { marked: { index: 2500, key: 'C' }, loaded: 2000, loadMore },
    });
    expect(loadMore).toHaveBeenCalledTimes(1);

    rerender({ marked: { index: 2500, key: 'C' }, loaded: 4000, loadMore });
    expect(loadMore).toHaveBeenCalledTimes(1);
  });

  it('no mark: goes nowhere', () => {
    const setOffset = vi.fn();
    renderHook(() => useFindNavigation({ marked: null, offset: 0, pageSize: 50, setOffset }));
    expect(setOffset).not.toHaveBeenCalled();
  });
});

describe('useTableFind + useFindNavigation together', () => {
  it('a single match: after paging away by hand, Enter goes back to it', async () => {
    const fetchMatches = vi.fn().mockResolvedValue({ total: 1, matches: [{ index: 130, key: 'C' }] });
    const setOffset = vi.fn();
    const { result, rerender } = renderHook(
      ({ offset }) => {
        const find = useTableFind({ fetchMatches, resetKey: 'q' });
        useFindNavigation({ marked: find.marked, offset, pageSize: 50, setOffset });
        return find;
      },
      { initialProps: { offset: 0 } },
    );
    await search(result, 'router');
    expect(setOffset).toHaveBeenLastCalledWith(100);

    rerender({ offset: 100 });
    rerender({ offset: 0 }); // the user paged back to the first page by hand
    setOffset.mockClear();
    await search(result, 'router');

    expect(setOffset).toHaveBeenCalledWith(100);
  });
});
