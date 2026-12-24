import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import PhoneTable from './PhoneTable';

const phone = vi.hoisted(() => ({ value: true }));
vi.mock('../../hooks/useIsPhone', () => ({ default: () => phone.value }));

const Tabla = ({ onEdit = () => {}, onAviso = () => {}, stock = 7, disabled = false, ...props }) => (
  <PhoneTable className="caja" {...props}>
    <table>
      <thead>
        <tr>
          <th>Producto</th>
          <th>Stock</th>
          <th>Nota</th>
          <th>Acciones</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td>Router AX55</td>
          <td>{stock}</td>
          <td>
            <input aria-label="Nota" defaultValue="frágil" />
          </td>
          <td>
            <button type="button" aria-label="Editar Router" onClick={onEdit} />
            <button type="button" title="Avisar" onClick={onAviso} disabled={disabled} />
          </td>
        </tr>
        <tr>
          <td colSpan={4}>Sin más datos</td>
        </tr>
      </tbody>
    </table>
  </PhoneTable>
);

const abrir = () => fireEvent.click(screen.getByText('Router AX55'));

describe('PhoneTable', () => {
  beforeEach(() => {
    phone.value = true;
  });

  it('opens the whole row on a tap: every column with its header, and every action', () => {
    render(<Tabla />);
    abrir();
    const hoja = within(screen.getByRole('dialog', { name: 'Router AX55' }));
    expect(hoja.getByText('Stock').nextElementSibling).toHaveTextContent('7');
    expect(hoja.getByText('Nota').nextElementSibling).toHaveTextContent('frágil');
    expect(hoja.getByRole('button', { name: 'Editar Router' })).toBeEnabled();
    expect(hoja.getByRole('button', { name: 'Avisar' })).toBeEnabled();
  });

  it('an action of the sheet runs the row\'s own button once and closes the sheet', () => {
    const onEdit = vi.fn();
    render(<Tabla onEdit={onEdit} />);
    abrir();
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Editar Router' }));
    expect(onEdit).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('a disabled action stays disabled in the sheet', () => {
    render(<Tabla disabled />);
    abrir();
    expect(within(screen.getByRole('dialog')).getByRole('button', { name: 'Avisar' })).toBeDisabled();
  });

  it('a tap on a control of the row runs that control and does not open the sheet', () => {
    const onEdit = vi.fn();
    render(<Tabla onEdit={onEdit} />);
    fireEvent.click(screen.getByRole('button', { name: 'Editar Router' }));
    fireEvent.click(screen.getByLabelText('Nota'));
    expect(onEdit).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('ignores a message row and the header', () => {
    render(<Tabla />);
    fireEvent.click(screen.getByText('Sin más datos'));
    fireEvent.click(screen.getByText('Producto'));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('closes the sheet when its row changes under it, so an action never lands on another row', async () => {
    const { rerender } = render(<Tabla />);
    abrir();
    rerender(<Tabla stock={3} />);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('keeps the sheet open when the page renders again with the same row', async () => {
    const { rerender } = render(<Tabla />);
    abrir();
    rerender(<Tabla />);
    await Promise.resolve();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('rowSheet={false} leaves the tap to the row', () => {
    render(<Tabla rowSheet={false} />);
    abrir();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('on a computer a click does nothing and the wrapper keeps its class', () => {
    phone.value = false;
    const { container } = render(<Tabla hint />);
    abrir();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByText(/Tocá una fila/)).toBeNull();
    expect(container.firstChild).toHaveClass('caja');
  });

  const abrirFila = (fila, encabezado = <th>Dato</th>) => {
    const tabla = (f) => (
      <PhoneTable>
        <table>
          <thead>
            <tr>
              <th>Producto</th>
              {encabezado}
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Router AX55</td>
              {f}
            </tr>
          </tbody>
        </table>
      </PhoneTable>
    );
    const vista = render(tabla(fila));
    abrir();
    return { hoja: within(screen.getByRole('dialog')), otra: (f) => vista.rerender(tabla(f)) };
  };

  it('a cell with a field keeps its other text too', () => {
    const { hoja } = abrirFila(
      <td>
        <input defaultValue="4" aria-label="Cantidad" /> de 10 u
        <select aria-label="Depósito" defaultValue="b">
          <option value="a">Norte</option>
          <option value="b">Sur</option>
        </select>
      </td>,
    );
    expect(hoja.getByText('Dato').nextElementSibling).toHaveTextContent('4 / Sur de 10 u');
  });

  it('shows a cell without a header, but not the checkbox that selects the row', () => {
    const { hoja } = abrirFila(
      <>
        <td>Vence mañana</td>
        <td>
          <input type="checkbox" aria-label="Seleccionar" />
        </td>
      </>,
      <>
        <th />
        <th />
      </>,
    );
    expect(hoja.getByText('Vence mañana')).toBeInTheDocument();
    expect(hoja.queryByText('No')).toBeNull();
  });

  it('offers an action that is not a <button>', () => {
    const { hoja } = abrirFila(
      <td>
        <span role="button" tabIndex={0}>
          Ver historial
        </span>
      </td>,
    );
    expect(hoja.getByRole('button', { name: 'Ver historial' })).toBeEnabled();
  });

  it('closes when an action of its row gets disabled, so the sheet never offers a dead button', async () => {
    const boton = (disabled) => (
      <td>
        <button type="button" disabled={disabled}>
          Pagar
        </button>
      </td>
    );
    const { otra } = abrirFila(boton(false));
    otra(boton(true));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('two buttons side by side are actions, not a line of data', () => {
    const { hoja } = abrirFila(
      <td>
        <button type="button">Editar</button>
        <button type="button">Borrar</button>
      </td>,
    );
    expect(hoja.queryByText('EditarBorrar')).toBeNull();
    expect(hoja.getByRole('button', { name: 'Borrar' })).toBeEnabled();
  });

  it('reads a checkbox with a name by its name, never as a "No" beside the state', () => {
    const { hoja } = abrirFila(
      <td>
        <span>Cobrado</span>
        <label>
          <input type="checkbox" readOnly checked={false} />
          Verificado
        </label>
      </td>,
    );
    expect(hoja.getByText('Dato').nextElementSibling).toHaveTextContent(/^Cobrado\s*Verificado: No$/);
  });

  it('an aria-disabled action stays disabled in the sheet', () => {
    const { hoja } = abrirFila(
      <td>
        <button type="button" aria-disabled="true">
          Aceptar
        </button>
      </td>,
    );
    expect(hoja.getByRole('button', { name: 'Aceptar' })).toBeDisabled();
  });

  it('a row that opens something of its own (data-opens) gets no sheet', () => {
    render(
      <PhoneTable>
        <table>
          <thead>
            <tr>
              <th>Cupón</th>
            </tr>
          </thead>
          <tbody>
            <tr data-opens>
              <td>Pagado por ML</td>
            </tr>
          </tbody>
        </table>
      </PhoneTable>,
    );
    fireEvent.click(screen.getByText('Pagado por ML'));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('a table inside another opens only its own row', () => {
    const head = (
      <thead>
        <tr>
          <th>Nombre</th>
        </tr>
      </thead>
    );
    render(
      <PhoneTable>
        <table>
          {head}
          <tbody>
            <tr>
              <td>
                <PhoneTable>
                  <table>
                    {head}
                    <tbody>
                      <tr>
                        <td>Línea inventada</td>
                      </tr>
                    </tbody>
                  </table>
                </PhoneTable>
              </td>
            </tr>
          </tbody>
        </table>
      </PhoneTable>,
    );
    fireEvent.click(screen.getByText('Línea inventada'));
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
  });

  // Review of phones 9, B1 and B2: the sheet took the focus from the field that the same tap had just opened.
  it.each([['the text', 'texto'], ['the rest of the cell', 'celda']])('a tap on %s of a cell edited by a tap opens no sheet', (_caso, donde) => {
    const editar = vi.fn();
    render(
      <PhoneTable>
        <table>
          <thead><tr><th>Producto</th><th>Costo</th><th>Stock</th></tr></thead>
          <tbody>
            <tr><td>Router</td><td data-testid="celda"><div data-tap="" data-testid="texto" onClick={editar}>$ 100</div></td><td>7</td></tr>
          </tbody>
        </table>
      </PhoneTable>,
    );
    fireEvent.click(screen.getByTestId(donde));
    expect(screen.queryByRole('dialog')).toBeNull();
    // The other cells still open the row.
    fireEvent.click(screen.getByText('7'));
    expect(screen.getByRole('dialog', { name: 'Router' })).toHaveTextContent('$ 100');
  });

  it('a value drawn as a button is data too, and a plain button is only an action', () => {
    render(
      <PhoneTable>
        <table>
          <thead><tr><th>Venta</th><th>Cliente</th><th>Detalle</th><th>Quitar</th></tr></thead>
          <tbody>
            <tr>
              <td>V-1</td>
              <td><button type="button" aria-label="Editar cliente">Persona Inventada</button></td>
              <td><button type="button" aria-label="Ver V-1">Ver</button></td>
              <td><button type="button" aria-label="Quitar">×</button></td>
            </tr>
          </tbody>
        </table>
      </PhoneTable>,
    );
    fireEvent.click(screen.getByText('V-1'));
    const datos = screen.getByRole('dialog').querySelector('dl');
    expect(datos).toHaveTextContent('ClientePersona Inventada');
    expect(datos).not.toHaveTextContent('Ver');
    expect(datos).not.toHaveTextContent('×');
  });
});
