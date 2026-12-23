/**
 * metricas-vendedor-scope S2 on the old por fuera dashboard: a user who may see only their own sales and has no GBP
 * seller linked gets a 403 with the reason; the screen shows that reason (an explained empty state), never a generic
 * error. Invented data only (the repo is public).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen } from '@testing-library/react';
import { renderWithRouter } from '../test/renderWithRouter';
import DashboardVentasFuera from './DashboardVentasFuera';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const SIN_LINK = 'Tu usuario no tiene un vendedor de GBP vinculado (Admin > Usuarios)';

beforeEach(() => {
  vi.mocked(api.get).mockReset();
});

describe('DashboardVentasFuera without a linked seller', () => {
  it('shows the reason of the 403 instead of a generic error', async () => {
    vi.mocked(api.get).mockRejectedValue({ response: { status: 403, data: { detail: SIN_LINK } } });

    renderWithRouter(<DashboardVentasFuera />);

    expect(await screen.findByRole('status')).toHaveTextContent(SIN_LINK);
    expect(screen.queryByText('Error al cargar el dashboard')).toBeNull();
  });
});
