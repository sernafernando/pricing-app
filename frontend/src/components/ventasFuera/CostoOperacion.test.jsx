import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CostoUnitarioCelda, EditarCostoBoton } from './CostoOperacion';

describe('Métricas por fuera: manual cost edit needs ventas_fuera.editar_costo', () => {
  it('without the permission the cost is plain text and the row has no edit action', () => {
    render(
      <>
        <CostoUnitarioCelda puedeEditar={false} onEditar={vi.fn()}>$ 1.000</CostoUnitarioCelda>
        <EditarCostoBoton puedeEditar={false} sinCosto={false} onEditar={vi.fn()} />
      </>,
    );
    expect(screen.getByText('$ 1.000')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('with the permission the cost cell and the row action open the edit', async () => {
    const user = userEvent.setup();
    const editarCelda = vi.fn();
    const editarFila = vi.fn();
    render(
      <>
        <CostoUnitarioCelda puedeEditar onEditar={editarCelda}>$ 1.000</CostoUnitarioCelda>
        <EditarCostoBoton puedeEditar sinCosto={false} onEditar={editarFila} />
      </>,
    );
    await user.click(screen.getByRole('button', { name: 'Editar costo unitario' }));
    await user.click(screen.getByRole('button', { name: 'Editar costo' }));
    expect(editarCelda).toHaveBeenCalledTimes(1);
    expect(editarFila).toHaveBeenCalledTimes(1);
  });

  it('a sale without cost offers Agregar costo', () => {
    render(<EditarCostoBoton puedeEditar sinCosto onEditar={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Agregar costo' })).toHaveTextContent('+$');
  });
});
