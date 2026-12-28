/** The button that opens a product's automatic Clásica deletion: its permission, and where it appears in Tienda. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import ClasicaAutoDeleteButton from './ClasicaAutoDeleteButton';
import { AccionesCell } from '../tienda/AccionesCell';

let granted = () => true;
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (code) => granted(code) }) }));
vi.mock('./ClasicaAutoDeleteProductModal', () => ({
  default: ({ itemId, descripcion, onClose, onRestored }) => (
    <div role="dialog">
      {`${itemId} ${descripcion}`}
      <button type="button" onClick={onRestored}>
        restored
      </button>
      <button type="button" onClick={onClose}>
        close
      </button>
    </div>
  ),
}));

const NAME = 'Borrado automático Clásica y restaurar';

beforeEach(() => {
  granted = () => true;
});

describe('ClasicaAutoDeleteButton', () => {
  it('opens and closes the product modal and passes the restore on', () => {
    const onRestored = vi.fn();
    render(<ClasicaAutoDeleteButton itemId={55} descripcion="Producto inventado" onRestored={onRestored} />);
    fireEvent.click(screen.getByRole('button', { name: NAME }));
    expect(screen.getByRole('dialog')).toHaveTextContent('55 Producto inventado');
    fireEvent.click(screen.getByRole('button', { name: 'restored' }));
    expect(onRestored).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('is not there without the permission to edit the Clásica price', () => {
    granted = (code) => code !== 'productos.editar_precio_clasica';
    render(<ClasicaAutoDeleteButton itemId={55} />);
    expect(screen.queryByRole('button', { name: NAME })).not.toBeInTheDocument();
  });

  it('is in the Acciones tab of the Tienda panel, not among the icons of the old table', () => {
    const producto = { item_id: 55, descripcion: 'Producto inventado' };
    const { unmount } = render(<AccionesCell p={producto} ctx={{}} etiquetas />);
    expect(screen.getByRole('button', { name: NAME })).toBeInTheDocument();
    unmount();
    render(<AccionesCell p={producto} ctx={{}} />);
    expect(screen.queryByRole('button', { name: NAME })).not.toBeInTheDocument();
  });
});
