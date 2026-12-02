/**
 * Publicaciones ML's keyboard shortcuts (Productos' `useProductosKeyboard`, over what this screen has): the arrows
 * move the focus over the list's rows (Enter opens the focused one, the table's own key), Ctrl+F the search, Ctrl+E
 * the export, `?` the help, and Ctrl+F1/F2/F3 copy the focused publication's product code and its two ML links.
 */
import { describe, it, expect, vi } from 'vitest';
import { useRef, useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TableShell from '../kit/TableShell';
import ModalTesla from '../ModalTesla';
import PriceEditCell from './PriceEditCell';
import usePublicacionesMLKeyboard from './usePublicacionesMLKeyboard';

const ROWS = Array.from({ length: 15 }, (_, index) => ({
  item_id: `MLA${index + 1}`,
  titulo: `Publicación ${index + 1}`,
  link: { codigo: index === 1 ? null : `COD-${index + 1}` },
  catalog_product_id: index === 0 ? 'MLA61813247' : null,
}));
const COLUMNS = [{ key: 'titulo', label: 'Título', render: (row) => row.titulo }];

function Harness({ onOpen = () => {}, onExport, onPaintRow, onToggleRow, onExtendRow, onCycleLayer, onCycleMode, onBulkAction, onOpenFilter, onToggleAutoRecalc, onShowInfo, keepRowOnEscape, showToast = () => {}, rows = ROWS }) {
  const searchRef = useRef(null);
  const [help, setHelp] = useState(false);
  const { navigating } = usePublicacionesMLKeyboard({
    searchRef,
    findRow: (key) => rows.find((row) => row.item_id === key),
    onExport,
    onPaintRow,
    onToggleRow,
    onExtendRow,
    onCycleLayer,
    onCycleMode,
    onBulkAction,
    onOpenFilter,
    onToggleAutoRecalc,
    onShowInfo,
    onToggleHelp: () => setHelp((open) => !open),
    keepRowOnEscape,
    showToast,
  });
  return (
    <div>
      <input ref={searchRef} aria-label="Buscar" />
      <div data-filter-search>
        <input aria-label="Buscar marca" />
      </div>
      {help && <p>Ayuda abierta</p>}
      {navigating && <p>Navegando</p>}
      <TableShell
        columns={COLUMNS}
        rows={ROWS}
        getRowKey={(row) => row.item_id}
        onRowClick={onOpen}
        ariaLabel="Publicaciones"
      />
    </div>
  );
}

const row = (n) => screen.getByText(`Publicación ${n}`).closest('tr');

// userEvent.setup() puts its own clipboard in place: what a shortcut copied is read back from it.
const copied = () => navigator.clipboard.readText();

describe('usePublicacionesMLKeyboard', () => {
  it('ArrowDown with nothing focused enters the list on its first row; the arrows then move the focus', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.keyboard('{ArrowDown}');
    expect(row(1)).toHaveFocus();
    await user.keyboard('{ArrowDown}{ArrowDown}');
    expect(row(3)).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(row(2)).toHaveFocus();
  });

  it('PageDown and PageUp jump ten rows, Home and End go to the ends, never past them', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.keyboard('{ArrowDown}{PageDown}');
    expect(row(11)).toHaveFocus();
    await user.keyboard('{PageDown}');
    expect(row(15)).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(row(15)).toHaveFocus();
    await user.keyboard('{Home}');
    expect(row(1)).toHaveFocus();
    await user.keyboard('{ArrowUp}{End}');
    expect(row(15)).toHaveFocus();
    await user.keyboard('{PageUp}');
    expect(row(5)).toHaveFocus();
  });

  // A virtualized TableShell puts each row in its own <tbody> (filtros S4): the arrows walk the table, not one tbody.
  function PerRowBodies({ virtual = false }) {
    const searchRef = useRef(null);
    usePublicacionesMLKeyboard({ searchRef, findRow: () => null, onToggleHelp: () => {}, showToast: () => {} });
    return (
      <table data-virtual={virtual ? '' : undefined}>
        {ROWS.slice(0, 4).map((r) => (
          <tbody key={r.item_id}>
            <tr data-clickable="" data-row-key={r.item_id} tabIndex={0}>
              <td>{r.titulo}</td>
            </tr>
          </tbody>
        ))}
      </table>
    );
  }

  it('the arrows walk every row of the table when each row is its own tbody', async () => {
    const user = userEvent.setup();
    render(<PerRowBodies />);
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}');
    expect(row(3)).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(row(2)).toHaveFocus();
  });

  it('Home and End in a virtualized table outside a scroller still go to its first and last rows', async () => {
    const user = userEvent.setup();
    render(<PerRowBodies virtual />);
    await user.keyboard('{ArrowDown}{End}');
    await waitFor(() => expect(row(4)).toHaveFocus());
    await user.keyboard('{Home}');
    await waitFor(() => expect(row(1)).toHaveFocus());
  });

  it('Enter opens the focused row', async () => {
    const onOpen = vi.fn();
    const user = userEvent.setup();
    render(<Harness onOpen={onOpen} />);
    await user.keyboard('{ArrowDown}{ArrowDown}{Enter}');
    expect(onOpen).toHaveBeenCalledWith(ROWS[1], expect.anything());
  });

  it('ArrowDown from a focused control outside the list leaves the focus there', async () => {
    const user = userEvent.setup();
    render(
      <>
        <button type="button">Fuera de la lista</button>
        <Harness />
      </>,
    );
    screen.getByRole('button', { name: 'Fuera de la lista' }).focus();
    await user.keyboard('{ArrowDown}');
    expect(screen.getByRole('button', { name: 'Fuera de la lista' })).toHaveFocus();
  });

  it('with another dialog open (a bulk action) no shortcut runs', async () => {
    const onExport = vi.fn();
    const user = userEvent.setup();
    render(
      <>
        <ModalTesla isOpen onClose={() => {}} title="Calcular Web Transf.">
          <p>Modal abierto</p>
        </ModalTesla>
        <Harness onExport={onExport} />
      </>,
    );
    await user.keyboard('{Control>}e{/Control}?');
    expect(onExport).not.toHaveBeenCalled();
    expect(screen.queryByText('Ayuda abierta')).not.toBeInTheDocument();
  });

  it('the arrows do nothing while the operator types in a field', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByLabelText('Buscar'));
    await user.keyboard('{ArrowDown}');
    expect(screen.getByLabelText('Buscar')).toHaveFocus();
  });

  it('Ctrl+F focuses the search', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.keyboard('{ArrowDown}{Control>}f{/Control}');
    expect(screen.getByLabelText('Buscar')).toHaveFocus();
  });

  it('Ctrl+F and Ctrl+E work with Caps Lock on', () => {
    const onExport = vi.fn();
    render(<Harness onExport={onExport} />);
    fireEvent.keyDown(document.body, { key: 'E', code: 'KeyE', ctrlKey: true });
    expect(onExport).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document.body, { key: 'F', code: 'KeyF', ctrlKey: true });
    expect(screen.getByLabelText('Buscar')).toHaveFocus();
  });

  it('Ctrl+E exports when the view can, and is left to the browser when it cannot', async () => {
    const onExport = vi.fn();
    const user = userEvent.setup();
    const { unmount } = render(<Harness onExport={onExport} />);
    await user.keyboard('{Control>}e{/Control}');
    expect(onExport).toHaveBeenCalledTimes(1);
    unmount();
    render(<Harness onExport={undefined} />);
    await user.keyboard('{Control>}e{/Control}');
    expect(onExport).toHaveBeenCalledTimes(1);
  });

  it('? toggles the help, but types a ? in a field', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.keyboard('?');
    expect(screen.getByText('Ayuda abierta')).toBeInTheDocument();
    await user.keyboard('?');
    expect(screen.queryByText('Ayuda abierta')).not.toBeInTheDocument();
    await user.click(screen.getByLabelText('Buscar'));
    await user.keyboard('?');
    expect(screen.queryByText('Ayuda abierta')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Buscar')).toHaveValue('?');
  });

  it("Ctrl+F1/F2/F3 copy the focused publication's product code and its two ML links, like Productos", async () => {
    const showToast = vi.fn();
    const user = userEvent.setup();
    render(<Harness showToast={showToast} />);
    await user.keyboard('{ArrowDown}{Control>}{F1}{/Control}');
    expect(await copied()).toBe('COD-1');
    await user.keyboard('{Control>}{F2}{/Control}');
    expect(await copied()).toBe('https://listado.mercadolibre.com.ar/COD-1_OrderId_PRICE_NoIndex_True');
    await user.keyboard('{Control>}{F3}{/Control}');
    expect(await copied()).toBe(
      'https://www.mercadolibre.com.ar/publicaciones/listado/promos?page=1&search=COD-1&sort=lowest_price',
    );
    await vi.waitFor(() => expect(showToast).toHaveBeenLastCalledWith('Enlace 2 copiado: COD-1'));
  });

  it('a focused row that is not a publication of the list says where copying works', async () => {
    const showToast = vi.fn();
    const user = userEvent.setup();
    render(<Harness showToast={showToast} rows={[]} />);
    await user.keyboard('{ArrowDown}{Control>}{F1}{/Control}');
    expect(showToast).toHaveBeenLastCalledWith('Los atajos de copia funcionan en la vista Publicaciones', 'error');
  });

  it('Ctrl+Shift+1 copies too (Ctrl+F1 is taken on some keyboards)', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.keyboard('{ArrowDown}{Control>}{Shift>}!{/Shift}{/Control}');
    expect(await copied()).toBe('COD-1');
  });

  it('copying says why it cannot: no focused publication, or one without a linked product', async () => {
    const showToast = vi.fn();
    const user = userEvent.setup();
    render(<Harness showToast={showToast} />);
    await user.keyboard('{Control>}{F1}{/Control}');
    expect(showToast).toHaveBeenLastCalledWith('Posicionate sobre una publicación (flecha abajo) para usar este atajo', 'error');
    await user.keyboard('{ArrowDown}{ArrowDown}{Control>}{F1}{/Control}');
    expect(showToast).toHaveBeenLastCalledWith('La publicación no tiene producto vinculado', 'error');
    expect(await copied()).toBe('');
  });
});

describe("r / w / o (S9): the focused row's product rebate, web transfer and fuera de tarjetas, as in Productos", () => {
  it('each key flips its toggle on the focused row', async () => {
    const onToggleRow = vi.fn();
    const user = userEvent.setup();
    render(<Harness onToggleRow={onToggleRow} />);
    await user.keyboard('{ArrowDown}r');
    expect(onToggleRow).toHaveBeenLastCalledWith('MLA1', 'rebate');
    await user.keyboard('{ArrowDown}w');
    expect(onToggleRow).toHaveBeenLastCalledWith('MLA2', 'web');
    await user.keyboard('o');
    expect(onToggleRow).toHaveBeenLastCalledWith('MLA2', 'tarjetas');
    // A held key repeats: only its first press flips.
    fireEvent.keyDown(document.activeElement, { key: 'r', code: 'KeyR', repeat: true });
    expect(onToggleRow).toHaveBeenCalledTimes(3);
  });

  it('says where to stand without a focused row, and never runs while typing, with a modifier or where not offered', async () => {
    const onToggleRow = vi.fn();
    const showToast = vi.fn();
    const user = userEvent.setup();
    const { unmount } = render(<Harness onToggleRow={onToggleRow} showToast={showToast} />);
    await user.keyboard('r');
    expect(showToast).toHaveBeenCalledWith('Posicionate sobre una publicación (flecha abajo) para usar este atajo', 'error');
    await user.click(screen.getByRole('textbox', { name: 'Buscar' }));
    await user.keyboard('rwo');
    screen.getByRole('textbox', { name: 'Buscar' }).blur();
    await user.keyboard('{ArrowDown}{Shift>}r{/Shift}');
    expect(onToggleRow).not.toHaveBeenCalled();
    unmount();
    showToast.mockClear();
    render(<Harness showToast={showToast} />);
    await user.keyboard('{ArrowDown}r');
    expect(showToast).not.toHaveBeenCalled();
  });
});

describe("Shift+Up / Shift+Down (S12d): move and check the row moved to, as in Productos", () => {
  it('moves the focus like the plain arrow and hands the new row to onExtendRow', async () => {
    const onExtendRow = vi.fn();
    const user = userEvent.setup();
    render(<Harness onExtendRow={onExtendRow} />);
    await user.keyboard('{ArrowDown}{Shift>}{ArrowDown}{ArrowDown}{/Shift}');
    expect(row(3)).toHaveFocus();
    expect(onExtendRow.mock.calls).toEqual([['MLA2'], ['MLA3']]);
    await user.keyboard('{Shift>}{ArrowUp}{/Shift}');
    expect(row(2)).toHaveFocus();
    expect(onExtendRow).toHaveBeenLastCalledWith('MLA2');
  });

  it('checks nothing with the plain arrows, past the last row, or where not offered', async () => {
    const onExtendRow = vi.fn();
    const user = userEvent.setup();
    const { unmount } = render(<Harness onExtendRow={onExtendRow} />);
    await user.keyboard('{ArrowDown}{ArrowDown}{End}{Shift>}{ArrowDown}{/Shift}');
    expect(row(15)).toHaveFocus();
    expect(onExtendRow).not.toHaveBeenCalled();
    unmount();
    render(<Harness />);
    await user.keyboard('{ArrowDown}{Shift>}{ArrowDown}{/Shift}');
    expect(row(2)).toHaveFocus();
  });
});

describe('colors (S8): 0-7 paint the focused row, F6/F7 change the layer, as in Productos', () => {
  it("0-7 paint the focused row's product with Productos' colors in Productos' order (0 = no color)", async () => {
    const onPaintRow = vi.fn();
    const user = userEvent.setup();
    render(<Harness onPaintRow={onPaintRow} />);
    await user.keyboard('{ArrowDown}{ArrowDown}1');
    expect(onPaintRow).toHaveBeenLastCalledWith('MLA2', 'rojo');
    await user.keyboard('7');
    expect(onPaintRow).toHaveBeenLastCalledWith('MLA2', 'gris');
    await user.keyboard('0');
    expect(onPaintRow).toHaveBeenLastCalledWith('MLA2', null);
    await user.keyboard('8');
    expect(onPaintRow).toHaveBeenCalledTimes(3);
  });

  it('says where to stand without a focused row, and never paints while typing or with a modifier', async () => {
    const onPaintRow = vi.fn();
    const showToast = vi.fn();
    const user = userEvent.setup();
    render(<Harness onPaintRow={onPaintRow} showToast={showToast} />);
    await user.keyboard('3');
    expect(showToast).toHaveBeenCalledWith('Posicionate sobre una publicación (flecha abajo) para usar este atajo', 'error');
    await user.click(screen.getByRole('textbox', { name: 'Buscar' }));
    await user.keyboard('3');
    screen.getByRole('textbox', { name: 'Buscar' }).blur();
    await user.keyboard('{ArrowDown}{Alt>}3{/Alt}');
    expect(onPaintRow).not.toHaveBeenCalled();
  });

  it('leaves the digits alone where painting is not offered', async () => {
    const showToast = vi.fn();
    const user = userEvent.setup();
    render(<Harness showToast={showToast} />);
    await user.keyboard('{ArrowDown}3');
    expect(showToast).not.toHaveBeenCalled();
  });

  it('F6 / F7 step to the previous / next layer, from anywhere but a field', async () => {
    const onCycleLayer = vi.fn();
    const user = userEvent.setup();
    render(<Harness onCycleLayer={onCycleLayer} />);
    expect(fireEvent.keyDown(document.body, { key: 'F7', code: 'F7' })).toBe(false);
    expect(onCycleLayer).toHaveBeenLastCalledWith(1);
    await user.keyboard('{F6}');
    expect(onCycleLayer).toHaveBeenLastCalledWith(-1);
    await user.click(screen.getByRole('textbox', { name: 'Buscar' }));
    await user.keyboard('{F7}');
    expect(onCycleLayer).toHaveBeenCalledTimes(2);
  });
});

describe("Ctrl+I: the focused row's product information, as in Productos", () => {
  it('opens it for the focused row (Ctrl or Cmd, the key not the character), taken from the browser', async () => {
    const onShowInfo = vi.fn();
    const user = userEvent.setup();
    render(<Harness onShowInfo={onShowInfo} />);
    await user.click(row(2));
    expect(fireEvent.keyDown(document.body, { key: 'i', code: 'KeyI', ctrlKey: true })).toBe(false);
    expect(onShowInfo).toHaveBeenLastCalledWith(ROWS[1].item_id);
    fireEvent.keyDown(document.body, { key: 'I', code: 'KeyI', metaKey: true });
    expect(onShowInfo).toHaveBeenCalledTimes(2);
  });

  it('with no row focused it says how, and it does nothing while typing', async () => {
    const onShowInfo = vi.fn();
    const showToast = vi.fn();
    const user = userEvent.setup();
    render(<Harness onShowInfo={onShowInfo} showToast={showToast} />);
    fireEvent.keyDown(document.body, { key: 'i', code: 'KeyI', ctrlKey: true });
    expect(onShowInfo).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Posicionate'), 'error');
    await user.click(screen.getByRole('textbox', { name: 'Buscar' }));
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Buscar' }), { key: 'i', code: 'KeyI', ctrlKey: true });
    expect(onShowInfo).not.toHaveBeenCalled();
  });

  it("Productos' info modal (`.modal-info-producto`) owns the keyboard while open: the arrows do not move the list", async () => {
    const user = userEvent.setup();
    render(
      <>
        <Harness />
        <div className="modal-overlay">
          <div className="modal-info-producto" />
        </div>
      </>,
    );
    await user.click(row(1));
    fireEvent.keyDown(row(1), { key: 'ArrowDown' });
    expect(row(1)).toHaveFocus();
  });
});

describe("Productos' navigation mode: a focused row is navigating, Escape leaves it", () => {
  it('reports navigating while a row has the focus, and Escape takes the focus off the row', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.queryByText('Navegando')).not.toBeInTheDocument();
    await user.keyboard('{ArrowDown}');
    expect(row(1)).toHaveFocus();
    expect(screen.getByText('Navegando')).toBeInTheDocument();
    expect(fireEvent.keyDown(row(1), { key: 'Escape' })).toBe(false);
    expect(row(1)).not.toHaveFocus();
    expect(screen.queryByText('Navegando')).not.toBeInTheDocument();
    // ArrowDown enters the list again, on its first row.
    await user.keyboard('{ArrowDown}');
    expect(row(1)).toHaveFocus();
  });

  it('leaving the list for the search ends navigating', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.keyboard('{ArrowDown}');
    await user.click(screen.getByRole('textbox', { name: 'Buscar' }));
    expect(screen.queryByText('Navegando')).not.toBeInTheDocument();
  });

  it('while the side panel owns Escape (`keepRowOnEscape`) the row keeps the focus', async () => {
    const user = userEvent.setup();
    render(<Harness keepRowOnEscape />);
    await user.keyboard('{ArrowDown}');
    expect(fireEvent.keyDown(row(1), { key: 'Escape' })).toBe(true);
    expect(row(1)).toHaveFocus();
  });

  it('a focused row that leaves the list (another page, a refetch) ends navigating', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.keyboard('{ArrowDown}');
    expect(screen.getByText('Navegando')).toBeInTheDocument();
    row(1).remove();
    await waitFor(() => expect(screen.queryByText('Navegando')).not.toBeInTheDocument());
  });

  it('Escape with no row focused, or with a modifier, is left to the others', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(fireEvent.keyDown(document.body, { key: 'Escape' })).toBe(true);
    await user.keyboard('{ArrowDown}');
    expect(fireEvent.keyDown(row(1), { key: 'Escape', shiftKey: true })).toBe(true);
    expect(row(1)).toHaveFocus();
  });

  it('while a dialog is open Escape is the dialog\'s: the row keeps the focus', async () => {
    const user = userEvent.setup();
    render(
      <>
        <Harness />
        <div className="modal-overlay-tesla" />
      </>,
    );
    await user.click(row(1));
    fireEvent.keyDown(row(1), { key: 'Escape' });
    expect(row(1)).toHaveFocus();
  });
});

describe("Productos' bulk and filter shortcuts (S9b)", () => {
  it('Ctrl+K opens Calcular Web Transf., Ctrl+Shift+P Calcular PVP, taken from the browser (Caps Lock or not)', () => {
    const onBulkAction = vi.fn();
    render(<Harness onBulkAction={onBulkAction} />);
    expect(fireEvent.keyDown(document.body, { key: 'k', code: 'KeyK', ctrlKey: true })).toBe(false);
    expect(onBulkAction).toHaveBeenLastCalledWith('web');
    expect(fireEvent.keyDown(document.body, { key: 'P', code: 'KeyP', ctrlKey: true, shiftKey: true })).toBe(false);
    expect(onBulkAction).toHaveBeenLastCalledWith('pvp');
    fireEvent.keyDown(document.body, { key: 'p', code: 'KeyP', ctrlKey: true });
    expect(onBulkAction).toHaveBeenCalledTimes(2);
  });

  it('Alt+M / Alt+S / Alt+P open the Marca, Subcategoría and PM filters (the key, not the character a Mac types)', () => {
    const onOpenFilter = vi.fn();
    render(<Harness onOpenFilter={onOpenFilter} />);
    expect(fireEvent.keyDown(document.body, { key: 'µ', code: 'KeyM', altKey: true })).toBe(false);
    expect(onOpenFilter).toHaveBeenLastCalledWith('marcas');
    fireEvent.keyDown(document.body, { key: 's', code: 'KeyS', altKey: true });
    expect(onOpenFilter).toHaveBeenLastCalledWith('subcategorias');
    fireEvent.keyDown(document.body, { key: 'p', code: 'KeyP', altKey: true });
    expect(onOpenFilter).toHaveBeenLastCalledWith('pms');
  });

  it('from a filter search Alt+letter switches filters; from any other field it does not', () => {
    const onOpenFilter = vi.fn();
    render(<Harness onOpenFilter={onOpenFilter} />);
    expect(fireEvent.keyDown(screen.getByLabelText('Buscar marca'), { key: 'p', code: 'KeyP', altKey: true })).toBe(false);
    expect(onOpenFilter).toHaveBeenLastCalledWith('pms');
    onOpenFilter.mockClear();
    expect(fireEvent.keyDown(screen.getByLabelText('Buscar'), { key: 'µ', code: 'KeyM', altKey: true })).toBe(true);
    expect(onOpenFilter).not.toHaveBeenCalled();
  });

  it('in a filter search, an Alt key that types a character (a Mac: Alt+C is ç) keeps typing it', () => {
    const onOpenFilter = vi.fn();
    render(<Harness onOpenFilter={onOpenFilter} />);
    for (const [key, code] of [['ç', 'KeyC'], ['µ', 'KeyM'], ['π', 'KeyP']]) {
      expect(fireEvent.keyDown(screen.getByLabelText('Buscar marca'), { key, code, altKey: true })).toBe(true);
    }
    expect(onOpenFilter).not.toHaveBeenCalled();
  });

  it('in a filter search, Alt+letter switches filters by the key on any layout (AZERTY: the A key types q)', () => {
    const onOpenFilter = vi.fn();
    render(<Harness onOpenFilter={onOpenFilter} />);
    expect(fireEvent.keyDown(screen.getByLabelText('Buscar marca'), { key: 'q', code: 'KeyA', altKey: true })).toBe(false);
    expect(onOpenFilter).toHaveBeenLastCalledWith('auditoria');
    expect(fireEvent.keyDown(screen.getByLabelText('Buscar marca'), { key: 'S', code: 'KeyS', altKey: true })).toBe(false);
    expect(onOpenFilter).toHaveBeenLastCalledWith('subcategorias');
  });

  it("Alt+A opens the Auditoría filters and Alt+C / Alt+F the presence ones (Productos' Avanzados), by the key", () => {
    const onOpenFilter = vi.fn();
    render(<Harness onOpenFilter={onOpenFilter} />);
    expect(fireEvent.keyDown(document.body, { key: 'å', code: 'KeyA', altKey: true })).toBe(false);
    expect(onOpenFilter).toHaveBeenLastCalledWith('auditoria');
    expect(fireEvent.keyDown(document.body, { key: 'ç', code: 'KeyC', altKey: true })).toBe(false);
    expect(onOpenFilter).toHaveBeenLastCalledWith('presencia');
    // Alt+F is the browsers' menu key: taken from them too.
    expect(fireEvent.keyDown(document.body, { key: 'ƒ', code: 'KeyF', altKey: true })).toBe(false);
    expect(onOpenFilter).toHaveBeenLastCalledWith('presencia');
    expect(onOpenFilter).toHaveBeenCalledTimes(3);
  });

  it("Alt+V steps through the price columns' modes (the key, not the character a Mac types), not while typing", async () => {
    const onCycleMode = vi.fn();
    const user = userEvent.setup();
    render(<Harness onCycleMode={onCycleMode} />);
    expect(fireEvent.keyDown(document.body, { key: '√', code: 'KeyV', altKey: true })).toBe(false);
    expect(onCycleMode).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('textbox', { name: 'Buscar' }));
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Buscar' }), { key: 'v', code: 'KeyV', altKey: true });
    expect(onCycleMode).toHaveBeenCalledTimes(1);
  });

  it("Alt+R flips Productos' Auto-recalcular cuotas (S12f2; the key, not the character a Mac types), once per press, not while typing", async () => {
    const onToggleAutoRecalc = vi.fn();
    const onToggleRow = vi.fn();
    const user = userEvent.setup();
    render(<Harness onToggleAutoRecalc={onToggleAutoRecalc} onToggleRow={onToggleRow} />);
    expect(fireEvent.keyDown(document.body, { key: '®', code: 'KeyR', altKey: true })).toBe(false);
    expect(onToggleAutoRecalc).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document.body, { key: 'r', code: 'KeyR', altKey: true, repeat: true });
    expect(onToggleAutoRecalc).toHaveBeenCalledTimes(1);
    // Plain r is still the focused row's rebate, never Auto-recalcular.
    await user.click(row(1));
    fireEvent.keyDown(document.body, { key: 'r', code: 'KeyR' });
    expect(onToggleRow).toHaveBeenCalledTimes(1);
    expect(onToggleAutoRecalc).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('textbox', { name: 'Buscar' }));
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Buscar' }), { key: 'r', code: 'KeyR', altKey: true });
    expect(onToggleAutoRecalc).toHaveBeenCalledTimes(1);
  });

  it('none of them runs while typing in a field', async () => {
    const onBulkAction = vi.fn();
    const onOpenFilter = vi.fn();
    const user = userEvent.setup();
    render(<Harness onBulkAction={onBulkAction} onOpenFilter={onOpenFilter} />);
    await user.click(screen.getByRole('textbox', { name: 'Buscar' }));
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Buscar' }), { key: 'k', code: 'KeyK', ctrlKey: true });
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Buscar' }), { key: 'm', code: 'KeyM', altKey: true });
    expect(onBulkAction).not.toHaveBeenCalled();
    expect(onOpenFilter).not.toHaveBeenCalled();
  });
});

// Price columns like `priceColumns`: an editable price is a PriceEditCell, the rebate here reads only (no editor), and
// the fourth row (a publication with no product) has no price at all.
const PRICE_COLUMNS = [
  { key: 'titulo', label: 'Título', render: (item) => item.titulo },
  ...['Clásica', 'Rebate', '3 Cuotas', '6 Cuotas'].map((name) => ({
    key: name,
    header: name,
    render: (item) =>
      name === 'Rebate' || item.item_id === 'MLA4' ? (
        <span>{`${name} ${item.item_id}`}</span>
      ) : (
        <PriceEditCell label={`${name} ${item.item_id}`} value={100} onSave={() => {}}>
          <span>100</span>
        </PriceEditCell>
      ),
  })),
];

function PriceHarness({ onOpen = () => {}, onExtendRow, keepRowOnEscape }) {
  const searchRef = useRef(null);
  usePublicacionesMLKeyboard({ searchRef, findRow: () => undefined, onExtendRow, keepRowOnEscape });
  return (
    <TableShell
      columns={PRICE_COLUMNS}
      rows={ROWS.slice(0, 4)}
      getRowKey={(item) => item.item_id}
      onRowClick={onOpen}
      ariaLabel="Publicaciones"
    />
  );
}

const cell = (name, n) => screen.getByRole('button', { name: new RegExp(`^Editar ${name} MLA${n}:`) });

describe('price cells, as in Productos: ←/→ across the prices, Home/End, Enter/Space edit, Tab inside, Esc out', () => {
  it("→ enters the focused row's first editable price; ←/→ walk the editable prices in order, never past the ends", async () => {
    const user = userEvent.setup();
    render(<PriceHarness />);
    await user.keyboard('{ArrowDown}{ArrowRight}');
    expect(cell('Clásica', 1)).toHaveFocus();
    // The rebate has no editor: → skips it.
    await user.keyboard('{ArrowRight}');
    expect(cell('3 Cuotas', 1)).toHaveFocus();
    await user.keyboard('{ArrowRight}{ArrowRight}');
    expect(cell('6 Cuotas', 1)).toHaveFocus();
    await user.keyboard('{ArrowLeft}{ArrowLeft}{ArrowLeft}');
    expect(cell('Clásica', 1)).toHaveFocus();
  });

  it('↑/↓ keep the price column on the row moved to, and Shift+↓ still checks that row', async () => {
    const onExtendRow = vi.fn();
    const user = userEvent.setup();
    render(<PriceHarness onExtendRow={onExtendRow} />);
    await user.keyboard('{ArrowDown}{ArrowRight}{ArrowRight}{ArrowDown}');
    expect(cell('3 Cuotas', 2)).toHaveFocus();
    await user.keyboard('{Shift>}{ArrowDown}{/Shift}');
    expect(cell('3 Cuotas', 3)).toHaveFocus();
    expect(onExtendRow).toHaveBeenCalledWith('MLA3');
    await user.keyboard('{ArrowUp}');
    expect(cell('3 Cuotas', 2)).toHaveFocus();
  });

  it('a row without that price keeps the row focused and the column for the next move', async () => {
    const user = userEvent.setup();
    render(<PriceHarness />);
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}{ArrowRight}{ArrowRight}{ArrowDown}');
    expect(row(4)).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(cell('3 Cuotas', 3)).toHaveFocus();
  });

  it('with a price active, Home/End go to the first/last price of the row', async () => {
    const user = userEvent.setup();
    render(<PriceHarness />);
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowRight}{End}');
    expect(cell('6 Cuotas', 2)).toHaveFocus();
    await user.keyboard('{Home}');
    expect(cell('Clásica', 2)).toHaveFocus();
  });

  it('with no price active, Home/End still go to the first/last row', async () => {
    const user = userEvent.setup();
    render(<PriceHarness />);
    await user.keyboard('{ArrowDown}{End}');
    expect(row(4)).toHaveFocus();
    await user.keyboard('{Home}');
    expect(row(1)).toHaveFocus();
  });

  it('Enter and Space open the active price, and the row stays closed', async () => {
    const onOpen = vi.fn();
    const user = userEvent.setup();
    render(<PriceHarness onOpen={onOpen} />);
    await user.keyboard('{ArrowDown}{ArrowRight}{Enter}');
    expect(screen.getByRole('textbox', { name: 'Clásica MLA1' })).toHaveFocus();
    await user.keyboard('{Escape}{ArrowRight} ');
    expect(screen.getByRole('textbox', { name: '3 Cuotas MLA1' })).toHaveFocus();
    expect(onOpen).not.toHaveBeenCalled();
  });

  it('Enter with no price active still opens the focused row', async () => {
    const onOpen = vi.fn();
    const user = userEvent.setup();
    render(<PriceHarness onOpen={onOpen} />);
    await user.keyboard('{ArrowDown}{Enter}');
    expect(onOpen).toHaveBeenCalledWith(ROWS[0], expect.anything());
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('Tab and Shift+Tab in an open editor stay in it', async () => {
    const user = userEvent.setup();
    render(<PriceHarness />);
    await user.keyboard('{ArrowDown}{ArrowRight}{Enter}{Tab}');
    expect(screen.getByRole('textbox', { name: 'Clásica MLA1' })).toHaveFocus();
    await user.keyboard('{Shift>}{Tab}{/Shift}');
    expect(screen.getByRole('textbox', { name: 'Clásica MLA1' })).toHaveFocus();
  });

  it('the arrows in an open editor stay in its input', async () => {
    const user = userEvent.setup();
    render(<PriceHarness />);
    await user.keyboard('{ArrowDown}{ArrowRight}{Enter}{ArrowRight}{ArrowDown}{End}');
    expect(screen.getByRole('textbox', { name: 'Clásica MLA1' })).toHaveFocus();
  });

  it('Esc closes the editor back on its price, and a second Esc leaves the prices for the row', async () => {
    const user = userEvent.setup();
    render(<PriceHarness />);
    await user.keyboard('{ArrowDown}{ArrowRight}{ArrowRight}{Enter}{Escape}');
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(cell('3 Cuotas', 1)).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(row(1)).toHaveFocus();
    // Back on the row, the arrows move rows again.
    await user.keyboard('{ArrowDown}');
    expect(row(2)).toHaveFocus();
  });

  it('Esc with no price active is left to the open side panel (`keepRowOnEscape`): the row keeps the focus', async () => {
    const user = userEvent.setup();
    render(<PriceHarness keepRowOnEscape />);
    await user.keyboard('{ArrowDown}{Escape}');
    expect(row(1)).toHaveFocus();
  });

  it("with no panel, Esc on the row leaves the navigation mode (Productos' banner), but Esc on a price only goes back to the row", async () => {
    const user = userEvent.setup();
    render(<PriceHarness />);
    await user.keyboard('{ArrowDown}{ArrowRight}{Escape}');
    expect(row(1)).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(row(1)).not.toHaveFocus();
  });
});

describe("Alt+K: the focused publication's catalog sellers list (/p/{CATALOG_ID}/s) in the ML side panel extension", () => {
  // The extension's content script marks <html> and relays `ml-open` messages to the side panel (utils/mlSidePanel).
  const withExtension = () => {
    document.documentElement.dataset.mlPanel = '1';
    return () => delete document.documentElement.dataset.mlPanel;
  };
  const panelOpens = () =>
    vi.mocked(window.postMessage).mock.calls.filter(([message]) => message?.type === 'ml-open');

  it('opens the catalog sellers page of the focused publication in the side panel', async () => {
    const cleanup = withExtension();
    const post = vi.spyOn(window, 'postMessage').mockImplementation(() => {});
    const showToast = vi.fn();
    const user = userEvent.setup();
    render(<Harness showToast={showToast} />);
    await user.keyboard('{ArrowDown}{Alt>}k{/Alt}');
    expect(panelOpens()).toEqual([
      [{ type: 'ml-open', url: 'https://www.mercadolibre.com.ar/p/MLA61813247/s' }, window.location.origin],
    ]);
    expect(showToast).not.toHaveBeenCalled();
    post.mockRestore();
    cleanup();
  });

  it('says why it cannot: no focused row, a row outside the Publicaciones view, no catalog, no extension', async () => {
    const post = vi.spyOn(window, 'postMessage').mockImplementation(() => {});
    const open = vi.spyOn(window, 'open').mockImplementation(() => null);
    const showToast = vi.fn();
    const user = userEvent.setup();
    const { unmount } = render(<Harness showToast={showToast} />);
    await user.keyboard('{Alt>}k{/Alt}');
    expect(showToast).toHaveBeenLastCalledWith('Posicionate sobre una publicación (flecha abajo) para usar este atajo', 'error');
    // The first row has a catalog, but the extension is not there: nothing opens, not even a new tab.
    await user.keyboard('{ArrowDown}{Alt>}k{/Alt}');
    expect(showToast).toHaveBeenLastCalledWith(
      'Alt+K abre el catálogo en el panel lateral: instalá la extensión ML Side Panel (o recargá la página)',
      'error',
    );
    const cleanup = withExtension();
    await user.keyboard('{ArrowDown}{Alt>}k{/Alt}');
    expect(showToast).toHaveBeenLastCalledWith('La publicación no pertenece a un catálogo de Mercado Libre', 'error');
    unmount();
    render(<Harness showToast={showToast} rows={[]} />);
    await user.keyboard('{ArrowDown}{Alt>}k{/Alt}');
    expect(showToast).toHaveBeenLastCalledWith('Alt+K funciona en la vista Publicaciones', 'error');
    expect(panelOpens()).toEqual([]);
    expect(open).not.toHaveBeenCalled();
    post.mockRestore();
    open.mockRestore();
    cleanup();
  });

  it('by the key, not the character a Mac types (Alt+K is ˚), and not while typing in a field', () => {
    const cleanup = withExtension();
    const post = vi.spyOn(window, 'postMessage').mockImplementation(() => {});
    render(<Harness />);
    fireEvent.keyDown(screen.getByLabelText('Buscar'), { key: '˚', code: 'KeyK', altKey: true });
    expect(panelOpens()).toEqual([]);
    row(1).focus();
    fireEvent.keyDown(row(1), { key: '˚', code: 'KeyK', altKey: true });
    expect(panelOpens()).toHaveLength(1);
    post.mockRestore();
    cleanup();
  });

  it('leaves Ctrl+K to the bulk Calcular Web Transf., as before', async () => {
    const cleanup = withExtension();
    const post = vi.spyOn(window, 'postMessage').mockImplementation(() => {});
    const onBulkAction = vi.fn();
    const user = userEvent.setup();
    render(<Harness onBulkAction={onBulkAction} />);
    await user.keyboard('{ArrowDown}{Control>}k{/Control}');
    expect(onBulkAction).toHaveBeenCalledWith('web');
    expect(panelOpens()).toEqual([]);
    post.mockRestore();
    cleanup();
  });
});
