/**
 * A publication's Auditoría tab (auditoria-pestana S1): its linked product's audit, with "Solo esta publicación".
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import AuditoriaTab from './AuditoriaTab';
import { PAGE_SIZE } from './ProductChangesTab';
import { productosAPI } from '../../../services/api';

const ENTRY = {
  id: 1,
  item_id: 4101,
  usuario_nombre: 'Ana Pérez',
  usuario_email: 'ana@example.com',
  tipo_accion: 'pxq_precio_publicado',
  valores_anteriores: null,
  valores_nuevos: { mla: 'MLA123', precio: 120 },
  fecha_cambio: '2026-12-01T14:30:00',
  comentario: null,
  es_masivo: false,
  productos_afectados: null,
};

beforeEach(() => {
  productosAPI.auditoria.mockReset();
  productosAPI.auditoria.mockResolvedValue({ data: [ENTRY] });
});

describe('AuditoriaTab', () => {
  it("reads the linked product's audit and narrows it to this publication on demand", async () => {
    const user = userEvent.setup();
    render(<AuditoriaTab detail={{ product: { item_id: 4101 } }} itemId="MLA123" />);

    expect(await screen.findByRole('article')).toHaveTextContent('Precio PxQ publicado');
    expect(productosAPI.auditoria).toHaveBeenCalledWith(4101, { limit: PAGE_SIZE + 1, offset: 0 });

    await user.click(screen.getByRole('button', { name: 'Solo esta publicación' }));

    await screen.findByRole('article');
    expect(productosAPI.auditoria).toHaveBeenLastCalledWith(4101, { limit: PAGE_SIZE + 1, offset: 0, mla: 'MLA123' });
  });
});
