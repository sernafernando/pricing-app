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

  describe('a date before later versions (backdating)', () => {
    const POSTERIOR = { id: 12, fecha_desde: '2026-09-02', fecha_hasta: null, costo_d_porcentaje: 6.5 };

    const cargarAtrasada = async (user) => {
      api.post.mockRejectedValueOnce({
        // a dict detail is the body itself (app/core/exceptions.py)
        response: { status: 409, data: { mensaje: 'Hay versiones posteriores', posteriores: [POSTERIOR] } },
      });
      render(<PanelConstantesPricing />);
      await user.click(await screen.findByRole('button', { name: '+ Nueva Versión (Futuro)' }));
      fireEvent.change(campo('Costo D (%):'), { target: { value: '8' } });
      fireEvent.change(screen.getByText('Fecha Desde:').closest('.form-group').querySelector('input'), {
        target: { value: '2026-06-01' },
      });
      await user.click(screen.getByRole('button', { name: 'Guardar' }));
      return screen.findByRole('dialog', { name: 'Versiones posteriores' });
    };

    it('asks whether the later versions take the new Costo D and shows the resulting timeline', async () => {
      const pregunta = await cargarAtrasada(userEvent.setup());

      const filas = within(pregunta).getAllByRole('row').slice(1).map((fila) => fila.textContent);
      expect(filas).toEqual(['2026-06-012026-09-028%8%', '2026-09-02abierta8%6.5%']);
      expect(window.alert).not.toHaveBeenCalled();
    });

    it('applying to the later versions resends it with aplicar_a_posteriores=true', async () => {
      const user = userEvent.setup();
      const pregunta = await cargarAtrasada(user);

      await user.click(within(pregunta).getByRole('button', { name: 'Aplicar también a las posteriores' }));

      expect(api.post).toHaveBeenLastCalledWith(
        '/pricing-constants',
        expect.objectContaining({ costo_d_porcentaje: 8, fecha_desde: '2026-06-01' }),
        { params: { aplicar_a_posteriores: true } },
      );
    });

    it('only until the next version resends it with aplicar_a_posteriores=false', async () => {
      const user = userEvent.setup();
      const pregunta = await cargarAtrasada(user);

      await user.click(within(pregunta).getByRole('button', { name: 'Solo hasta la próxima versión' }));

      expect(api.post).toHaveBeenLastCalledWith(
        '/pricing-constants',
        expect.objectContaining({ costo_d_porcentaje: 8 }),
        { params: { aplicar_a_posteriores: false } },
      );
    });
  });

  describe('the save result is shown inline, never in a browser alert', () => {
    const guardar = async (user) => {
      render(<PanelConstantesPricing />);
      await user.click(await screen.findByRole('button', { name: '+ Nueva Versión (Futuro)' }));
      fireEvent.change(screen.getByText('Fecha Desde:').closest('.form-group').querySelector('input'), {
        target: { value: '2026-12-20' },
      });
      await user.click(screen.getByRole('button', { name: 'Guardar' }));
    };

    it('a saved version shows its confirmation', async () => {
      api.post.mockResolvedValueOnce({ data: { id: 30 } });
      await guardar(userEvent.setup());

      expect(await screen.findByRole('status')).toHaveTextContent('Nueva versión de constantes creada correctamente');
      expect(window.alert).not.toHaveBeenCalled();
    });

    it('a refused save shows the API message in the form', async () => {
      api.post.mockRejectedValueOnce({
        response: {
          status: 400,
          data: {
            error: { code: 'VALIDATION_ERROR', message: 'Ya existe una versión de constantes para la fecha 2026-12-20' },
          },
        },
      });
      await guardar(userEvent.setup());

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Ya existe una versión de constantes para la fecha 2026-12-20',
      );
      expect(window.alert).not.toHaveBeenCalled();
    });
  });

  describe('a past date before other versions only changes Costo D (owner)', () => {
    const ENERO = { ...ACTUAL, id: 1, fecha_desde: '2026-01-01', fecha_hasta: '2026-09-02', varios_porcentaje: 5 };
    const SETIEMBRE = { ...ACTUAL, id: 2, fecha_desde: '2026-09-02', fecha_hasta: null, varios_porcentaje: 9 };

    beforeEach(() => {
      api.get.mockImplementation((url) =>
        Promise.resolve({ data: url === '/pricing-constants' ? [SETIEMBRE, ENERO] : SETIEMBRE }),
      );
    });

    const abrirConFecha = async (user, fecha) => {
      render(<PanelConstantesPricing />);
      await user.click(await screen.findByRole('button', { name: '+ Nueva Versión (Futuro)' }));
      fireEvent.change(screen.getByText('Fecha Desde:').closest('.form-group').querySelector('input'), {
        target: { value: fecha },
      });
    };

    it('shows only Costo D and says the other values stay as they were that date', async () => {
      await abrirConFecha(userEvent.setup(), '2026-06-01');

      const form = document.querySelector('.form-constantes');
      expect(within(form).queryByText('Monto Tier 1:')).not.toBeInTheDocument();
      expect(within(form).queryByText('Varios (%):')).not.toBeInTheDocument();
      expect(within(form).getByText('Costo D (%):')).toBeInTheDocument();
      expect(within(form).getByRole('note')).toHaveTextContent(
        'Fecha anterior a otras versiones: solo cambia el Costo D. Los demás valores quedan como estaban en la versión vigente esa fecha. Para cambiar Varios o los tiers, cargá una versión nueva con la fecha de hoy.',
      );
    });

    it('sends only the date and Costo D', async () => {
      const user = userEvent.setup();
      await abrirConFecha(user, '2026-06-01');
      fireEvent.change(campo('Costo D (%):'), { target: { value: '8' } });

      await user.click(screen.getByRole('button', { name: 'Guardar' }));

      expect(api.post).toHaveBeenCalledWith('/pricing-constants', { fecha_desde: '2026-06-01', costo_d_porcentaje: 8 });
    });

    it('a date after every version is the normal form with all the values', async () => {
      await abrirConFecha(userEvent.setup(), '2026-12-20');

      const form = document.querySelector('.form-constantes');
      expect(within(form).getByText('Monto Tier 1:')).toBeInTheDocument();
      expect(within(form).queryByRole('note')).not.toBeInTheDocument();
    });
  });
});
