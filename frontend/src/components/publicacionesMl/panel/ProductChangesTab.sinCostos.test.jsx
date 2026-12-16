/**
 * The server drops the audit values the web hides from the user (a sale's cost without its permission)
 * (auditoria-costos-web-bug-tarea.md): the change still shows, with no empty lines block.
 */
import { it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import ProductChangesTab from './ProductChangesTab';
import { productosAPI } from '../../../services/api';

vi.mock('../../../services/api', () => ({
  default: {
    get: vi.fn(() => Promise.resolve({ data: [] })),
    interceptors: { request: { use: vi.fn() }, response: { use: vi.fn() } },
  },
  productosAPI: { auditoria: vi.fn() },
  registerAuthFailureHandler: vi.fn(),
}));

it('a cost change with its values hidden shows who and what, and no empty lines', async () => {
  productosAPI.auditoria.mockResolvedValue({
    data: [
      {
        id: 1,
        item_id: 4101,
        usuario_nombre: 'Ana Pérez',
        usuario_email: 'ana@example.com',
        tipo_accion: 'venta_costo_editado',
        valores_anteriores: {},
        valores_nuevos: {},
        fecha_cambio: '2026-10-20T14:30:00',
        comentario: null,
      },
    ],
  });

  render(<ProductChangesTab productItemId={4101} />);
  const card = await screen.findByRole('article');

  expect(card).toHaveTextContent('Ana Pérez');
  expect(card.querySelector('[data-line]')).toBeNull();
  const emptyBlocks = [...card.querySelectorAll('div')].filter((el) => el.childNodes.length === 0);
  expect(emptyBlocks).toEqual([]);
});
