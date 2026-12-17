import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import api from '../../services/api';
import GenerarPdf from './GenerarPdf';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

const LOGISTICAS = [
  { id: 1, nombre: 'Elite', activa: true },
  { id: 2, nombre: 'Otra mensajería', activa: true },
  { id: 3, nombre: 'Vieja', activa: false },
];

const abrir = (props = {}) => {
  render(<GenerarPdf logisticas={LOGISTICAS} fechaDesde="2026-12-17" fechaHasta="2026-12-17" {...props} />);
  fireEvent.click(screen.getByRole('button', { name: /Generar PDF/ }));
  return document.body;
};

describe('GenerarPdf', () => {
  beforeEach(() => vi.clearAllMocks());

  it('opens a menu with the active mensajerías and the address type, comercial by default', () => {
    const modal = abrir();
    const mensajeria = within(modal).getByLabelText('Mensajería');
    expect(within(mensajeria).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Elegí una mensajería',
      'Elite',
      'Otra mensajería',
    ]);
    expect(within(modal).getByLabelText('Domicilio')).toHaveValue('comercial');
    expect(within(modal).getByRole('button', { name: 'Generar' })).toBeDisabled();
  });

  it('generates for the chosen mensajería, address type and the screen dates, and shows the counts', async () => {
    api.post.mockResolvedValue({ data: { generados: 2, ya_tenian: 1, fallidos: 1, pdf_id: 'p1', error: 'No se puede imprimir' } });
    const modal = abrir({ fechaDesde: '2026-12-16' });
    fireEvent.change(within(modal).getByLabelText('Mensajería'), { target: { value: '1' } });
    fireEvent.change(within(modal).getByLabelText('Domicilio'), { target: { value: 'particular' } });
    fireEvent.click(within(modal).getByRole('button', { name: 'Generar' }));
    const resultado = await within(modal).findByRole('status');
    expect(api.post).toHaveBeenCalledWith('/etiquetas-envio/pdf', {
      logistica_id: 1,
      domicilio: 'particular',
      fecha_desde: '2026-12-16',
      fecha_hasta: '2026-12-17',
    });
    expect(resultado).toHaveTextContent('Generadas2');
    expect(resultado).toHaveTextContent('Ya tenían PDF1');
    expect(resultado).toHaveTextContent('Fallaron1');
    expect(within(resultado).getByRole('button', { name: /Descargar PDF/ })).toBeInTheDocument();
  });

  it('without new labels the earlier PDFs can still be downloaded', async () => {
    api.post.mockResolvedValue({
      data: {
        generados: 0,
        ya_tenian: 3,
        fallidos: 0,
        pdf_id: null,
        error: null,
        anteriores: [{ id: 'p0', created_at: '2026-12-17T14:05:00-03:00', cantidad: 3 }],
      },
    });
    api.get.mockResolvedValue({ data: new Blob(['%PDF']), headers: {} });
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:pdf');
    globalThis.URL.revokeObjectURL = vi.fn();
    const modal = abrir();
    fireEvent.change(within(modal).getByLabelText('Mensajería'), { target: { value: '2' } });
    fireEvent.click(within(modal).getByRole('button', { name: 'Generar' }));
    const resultado = await within(modal).findByRole('status');
    expect(resultado).toHaveTextContent('No hay etiquetas nuevas para poner en un PDF.');
    expect(within(resultado).queryByRole('button', { name: /Descargar PDF/ })).not.toBeInTheDocument();
    fireEvent.click(within(resultado).getByRole('button', { name: /PDF del 17\/12.*\(3\)/ }));
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith('/etiquetas-envio/pdf/p0/archivo', { responseType: 'blob' }),
    );
  });

  it('a failed request shows the server message', async () => {
    api.post.mockRejectedValue({ response: { data: { error: { message: 'Mensajería no encontrada' } } } });
    const modal = abrir();
    fireEvent.change(within(modal).getByLabelText('Mensajería'), { target: { value: '1' } });
    fireEvent.click(within(modal).getByRole('button', { name: 'Generar' }));
    await waitFor(() => expect(within(modal).getByRole('alert')).toHaveTextContent('Mensajería no encontrada'));
  });
});
