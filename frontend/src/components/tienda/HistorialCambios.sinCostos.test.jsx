/**
 * The server drops the audit values the web hides from the user (a sale's cost without its permission)
 * (auditoria-costos-web-bug-tarea.md): the cells read "-" instead of staying blank.
 */
import { it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { HistorialCambios } from './HistorialCambios';

it('a cost change with its values hidden shows a dash in both value cells', () => {
  render(
    <HistorialCambios
      datos={[
        {
          id: 1,
          usuario_nombre: 'Ana Pérez',
          usuario_email: 'ana@example.com',
          tipo_accion: 'venta_costo_editado',
          valores_anteriores: {},
          valores_nuevos: {},
          fecha_cambio: '2026-10-20T14:30:00',
        },
      ]}
    />,
  );

  const cells = screen.getAllByRole('cell');
  expect(cells.at(-2)).toHaveTextContent(/^-$/);
  expect(cells.at(-1)).toHaveTextContent(/^-$/);
});
