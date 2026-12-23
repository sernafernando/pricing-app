/** ControlGbp (incident 11/12 B1): an upload's PDF documents against GBP's: faltan, sobran (why) and difieren. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import api from '../../services/api';
import ControlGbp from './ControlGbp';
import { CONTROL, CONTROL_LIMPIO } from './fixtures';

vi.mock('../../services/api', () => ({
  default: { get: vi.fn() },
}));

beforeEach(() => {
  vi.clearAllMocks();
});

describe('ControlGbp', () => {
  it('reads GET /ventas-fuera-pdf/cargas/{id}/control and lists faltan, sobran with the reason and difieren', async () => {
    api.get.mockResolvedValueOnce({ data: CONTROL });
    render(<ControlGbp cargaId={31} />);

    const control = await screen.findByRole('region', { name: 'Control GBP de la carga' });
    expect(api.get).toHaveBeenCalledWith('/ventas-fuera-pdf/cargas/31/control');
    expect(control).toHaveTextContent('140 coinciden · 1 faltan en el PDF · 1 sobran · 1 difieren');
    expect(within(screen.getByRole('region', { name: 'Faltan en el PDF (están en GBP)' })).getByText('Fc A 0003-00004501')).toBeInTheDocument();
    const sobran = screen.getByRole('region', { name: 'Sobran (GBP no los cuenta)' });
    expect(within(sobran).getByText('vendedor excluido')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Difieren' })).toHaveTextContent('unidades distintas (PDF 2 · GBP 1)');
  });

  it('says the PDF matches when nothing differs', async () => {
    api.get.mockResolvedValueOnce({ data: CONTROL_LIMPIO });
    render(<ControlGbp cargaId={31} />);
    expect(await screen.findByText('El PDF coincide con GBP documento por documento.')).toBeInTheDocument();
  });

  it('shows the error when the control cannot be built', async () => {
    api.get.mockRejectedValueOnce({ response: { status: 404, data: { error: { code: 'NOT_FOUND', message: 'Carga inexistente' } } } });
    render(<ControlGbp cargaId={99} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Carga inexistente');
  });
});
