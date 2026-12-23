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
});
