import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useVirtualRows } from './useVirtualRows';

afterEach(() => {
  document.body.innerHTML = '';
});

// buscar-en-tabla: a table only ever scrolls to its own marked row, never another table's on the same page.
describe('useVirtualRows markedKey', () => {
  it('without its own container it scrolls nothing rather than another table\'s marked row', () => {
    const foreign = document.createElement('div');
    foreign.setAttribute('data-find-match', '');
    document.body.appendChild(foreign);
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView');

    renderHook(() => useVirtualRows({ rows: [{ id: 'A' }], getRowKey: (row) => row.id, markedKey: 'A' }));

    expect(scroll.mock.contexts).not.toContain(foreign);
    scroll.mockRestore();
  });

  it('with its container it scrolls the marked row inside it', () => {
    const foreign = document.createElement('div');
    foreign.setAttribute('data-find-match', '');
    const own = document.createElement('table');
    own.innerHTML = '<tbody><tr data-find-match><td>A</td></tr></tbody>';
    document.body.append(foreign, own);
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView');

    renderHook(() =>
      useVirtualRows({ rows: [{ id: 'A' }], getRowKey: (row) => row.id, markedKey: 'A', listRef: { current: own } }),
    );

    expect(scroll.mock.contexts).toEqual([own.querySelector('tr')]);
    scroll.mockRestore();
  });
});
