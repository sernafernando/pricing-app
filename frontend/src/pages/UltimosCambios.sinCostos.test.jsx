/**
 * The server drops the audit values the web hides from the user (a sale's cost without its permission)
 * (auditoria-costos-web-bug-tarea.md): the value cells read "-" instead of staying blank.
 */
import { it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import UltimosCambios from './UltimosCambios';
import api from '../services/api';

vi.mock('../services/api', () => ({
  default: {
    get: vi.fn(),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
  registerAuthFailureHandler: vi.fn(),
}));

it('a cost change with its values hidden shows a dash in both value cells', async () => {
  api.get.mockResolvedValue({
    data: [
      {
        id: 1,
        fecha_cambio: '2026-10-20T14:30:00',
        usuario_nombre: 'Ana Pérez',
        usuario_email: 'ana@example.com',
        tipo_accion: 'venta_costo_editado',
        valores_anteriores: {},
        valores_nuevos: {},
        comentario: null,
        item_id: 4101,
        codigo: 'A-1',
        descripcion: 'Producto demo',
        marca: null,
      },
    ],
  });

  render(<UltimosCambios />);
  const fila = (await screen.findByText('A-1')).closest('tr');
  const valores = [...fila.querySelectorAll('td small')].map((el) => el.textContent);

  expect(valores).toContain('-');
  expect(valores.filter((t) => t === '')).toEqual([]);
});
