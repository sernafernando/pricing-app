/**
 * Costo D % as a dated pricing constant (owner 11/12): shown with the current values and in each version, and sent
 * with a new version like varios. Mocked API; invented values.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import PanelConstantesPricing from './PanelConstantesPricing';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

const ACTUAL = { id: 1, fecha_desde: '2026-01-01', fecha_hasta: null, varios_porcentaje: 6.5, costo_d_porcentaje: 6.5 };

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(window, 'alert').mockImplementation(() => {});
  api.get.mockImplementation((url) => Promise.resolve({ data: url === '/pricing-constants' ? [ACTUAL] : ACTUAL }));
  api.post.mockResolvedValue({ data: { id: 2 } });
});

// The current values show the same labels: the form's field is the one inside a `.form-group`.
const campo = (label) =>
  screen
    .getAllByText(label)
    .map((el) => el.closest('.form-group'))
    .find(Boolean)
    .querySelector('input');

describe('PanelConstantesPricing - Costo D', () => {
  it('shows the current Costo D % and the one of each version', async () => {
    render(<PanelConstantesPricing />);
    const actual = (await screen.findByText('Costo D (%):')).closest('.constante-item');
    expect(within(actual).getByText('6.5%')).toBeInTheDocument();
    const enVersion = screen.getByText('Costo D', { selector: '.version-param-label' }).closest('.version-param');
    expect(within(enVersion).getByText('6.5%')).toBeInTheDocument();
  });

  it('sends Costo D % with a new version from its date', async () => {
    const user = userEvent.setup();
    render(<PanelConstantesPricing />);
    await user.click(await screen.findByRole('button', { name: '+ Nueva Versión (Futuro)' }));

    fireEvent.change(campo('Costo D (%):'), { target: { value: '8' } });
    fireEvent.change(screen.getByText('Fecha Desde:').closest('.form-group').querySelector('input'), {
      target: { value: '2026-11-01' },
    });
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(api.post).toHaveBeenCalledWith(
      '/pricing-constants',
      expect.objectContaining({ costo_d_porcentaje: 8, fecha_desde: '2026-11-01' }),
    );
  });

  it('an empty Costo D is a validation error, never sent', async () => {
    const user = userEvent.setup();
    render(<PanelConstantesPricing />);
    await user.click(await screen.findByRole('button', { name: '+ Nueva Versión (Futuro)' }));

    fireEvent.change(campo('Costo D (%):'), { target: { value: '' } });
    await user.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(screen.getByRole('alert')).toHaveTextContent('Costo D (%) es obligatorio: un porcentaje entre 0 y 100');
    expect(window.alert).not.toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();
  });
});
