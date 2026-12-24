/** Bell: a mention in a sale's chat opens that sale and is marked as read; other notices are no links. */
import { beforeEach, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import api from '../services/api';
import NotificationBell from './NotificationBell';

vi.mock('../contexts/SSEContext', () => ({ useSSE: () => ({ isDegraded: () => false }) }));
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));

const group = (tipo, id, mensaje) => ({
  item_id: 41,
  tipo,
  markup_real: null,
  count: 1,
  ultima_fecha: '2026-12-23T18:42:00Z',
  notificacion_reciente: { id, tipo, mensaje, leida: false, severidad: 'INFO', estado: 'PENDIENTE' },
  notificaciones_ids: [id],
});

function Where() {
  const { pathname, search } = useLocation();
  return <output>{pathname + search}</output>;
}

beforeEach(() => {
  api.post.mockResolvedValue({ data: {} });
  api.get.mockImplementation((url) =>
    Promise.resolve({
      data: url.endsWith('/agrupadas')
        ? [group('chat.sales_order', 901, 'Ana te mencionó en la venta N° 41: ¿lo ves?'), group('stock_bajo', 902, 'Queda poco')]
        : { no_leidas: 2 },
    }),
  );
});

it('opens the sale of a mention', async () => {
  render(
    <MemoryRouter>
      <NotificationBell />
      <Where />
    </MemoryRouter>,
  );
  await userEvent.click(screen.getByRole('button', { name: 'Notificaciones' }));
  const link = await screen.findByRole('link', { name: /Ana te mencionó/ });
  expect(screen.getByText('Te mencionaron en una venta')).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /Queda poco/ })).not.toBeInTheDocument();
  await userEvent.click(link);
  expect(screen.getByRole('status')).toHaveTextContent('/ventas-fuera-pedidos?venta=41');
  expect(api.post).toHaveBeenCalledWith('/notificaciones/bulk', { ids: [901], accion: 'leida' });
});
