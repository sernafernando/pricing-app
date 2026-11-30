/**
 * /notificaciones "Preferencias": the user's notification subscriptions next to the inbox (owner L47/L48).
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderWithRouter } from '../test/renderWithRouter';
import api, { notificacionSuscripcionesAPI } from '../services/api';
import Notificaciones from './Notificaciones';

const stats = { total: 0, no_leidas: 0, por_tipo: {}, no_leidas_por_familia: {} };

describe('Notificaciones page — Preferencias', () => {
  beforeEach(() => {
    api.get.mockImplementation((url) => {
      if (url === '/notificaciones/stats') return Promise.resolve({ data: stats });
      if (url === '/notificaciones/total') return Promise.resolve({ data: { total: 0, pms: [] } });
      return Promise.resolve({ data: [] });
    });
    notificacionSuscripcionesAPI.mias.mockResolvedValue({
      data: {
        usuario_id: 1,
        usuario_nombre: 'Test User',
        puede_editar: false,
        tipos: [
          {
            tipo: 'compras.factura_cargada',
            label: 'Factura cargada en un pedido de compra',
            familia: 'compras',
            por_defecto: true,
            override: null,
            recibe: true,
          },
        ],
      },
    });
  });

  it('starts on the inbox and switches to the read-only subscriptions', async () => {
    renderWithRouter(<Notificaciones />);
    const seccion = await screen.findByRole('group', { name: 'Sección' });
    expect(screen.getByRole('button', { name: 'Bandeja' })).toHaveAttribute('aria-pressed', 'true');
    expect(notificacionSuscripcionesAPI.mias).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole('button', { name: 'Preferencias' }));

    expect(seccion).toBeInTheDocument();
    expect(await screen.findByText('Factura cargada en un pedido de compra')).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Recibe' })).toBeDisabled();
    expect(screen.queryByRole('tablist', { name: 'Familias de notificaciones' })).not.toBeInTheDocument();
  });
});
