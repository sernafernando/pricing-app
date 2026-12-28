/** Config Operaciones → Tamaños de bulto: loads the cutoffs and the auto-load switch, saves them as numbers. */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import TabTamanosBulto from './TabTamanosBulto';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));

const CONFIG = {
  chico_max_volumen_cm3: '4000.00',
  chico_max_peso_kg: '1.000',
  mediano_max_volumen_cm3: '20000.00',
  mediano_max_peso_kg: '5.000',
  grande_lado_cm: '60.00',
  auto_cargar: true,
  dias_copia: 7,
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockResolvedValue({ data: CONFIG });
});

describe('TabTamanosBulto', () => {
  it('saves the edited cutoffs as numbers and the switch', async () => {
    api.put.mockResolvedValue({ data: { ...CONFIG, grande_lado_cm: '70.00', auto_cargar: false } });
    render(<TabTamanosBulto />);
    const lado = await screen.findByLabelText('Grande si algún lado supera (cm)');
    expect(lado).toHaveValue(60);
    fireEvent.change(lado, { target: { value: '70' } });
    const dias = screen.getByLabelText('Días que se guarda la copia de cada etiqueta impresa');
    expect(dias).toHaveValue(7);
    expect(dias).toHaveAttribute('min', '1');
    expect(dias).toHaveAttribute('step', '1');
    fireEvent.change(dias, { target: { value: '10' } });
    fireEvent.click(screen.getByLabelText(/Al imprimir, cargar automáticamente/));
    fireEvent.click(screen.getByRole('button', { name: /Guardar/ }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/config-operaciones/tamanos-bulto', {
        chico_max_volumen_cm3: 4000,
        chico_max_peso_kg: 1,
        mediano_max_volumen_cm3: 20000,
        mediano_max_peso_kg: 5,
        grande_lado_cm: 70,
        auto_cargar: false,
        dias_copia: 10,
      }),
    );
    expect(await screen.findByRole('status')).toHaveTextContent('Guardado');
  });

  it('shows the validation message the API returns', async () => {
    api.put.mockRejectedValue({
      response: { data: { detail: [{ msg: 'Value error, Los cortes de mediano no pueden ser menores que los de chico' }] } },
    });
    render(<TabTamanosBulto />);
    fireEvent.click(await screen.findByRole('button', { name: /Guardar/ }));
    expect(await screen.findByRole('status')).toHaveTextContent('Los cortes de mediano no pueden ser menores');
  });
});
