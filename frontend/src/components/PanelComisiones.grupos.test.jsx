/**
 * Commission groups (owner 18/12): "no puedo asignarle comisiones nuevas tampoco no solo viejas, no las trae el
 * asignador de comisiones". A group created without a % must show up in the assigner, block saving until it has one,
 * and get its % filled into the past versions. Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import PanelComisiones from './PanelComisiones';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() } }));

const ADICIONALES = [3, 6, 9, 12].map((cuotas) => ({ cuotas, adicional: 1 }));
// Group 14 exists but no version has its %.
const VIGENTE = {
  id: 2,
  nombre: 'Septiembre',
  descripcion: null,
  activo: true,
  fecha_desde: '2026-09-02',
  fecha_hasta: null,
  comisiones_base: [1, 2].map((grupo_id) => ({ grupo_id, comision_base: 12.5 })),
  adicionales_cuota: ADICIONALES,
};
const GRUPOS = [1, 2, 14].map((id) => ({ id, nombre: id === 14 ? 'Computación' : `Grupo ${id}`, activo: true }));

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(window, 'alert').mockImplementation(() => {});
  vi.spyOn(window, 'confirm').mockImplementation(() => true);
  api.get.mockImplementation(async (url) => {
    if (url === '/comisiones/vigente') return { data: VIGENTE };
    if (url === '/comisiones/versiones') return { data: [VIGENTE] };
    if (url === '/admin/grupos-comision') return { data: GRUPOS };
    return { data: [] };
  });
  api.post.mockResolvedValue({ data: { grupo_id: 14, versions_filled: [2] } });
});

describe('a group without any % yet', () => {
  it('appears in a new version, empty, and saving asks for its %', async () => {
    render(<PanelComisiones />);
    fireEvent.click(await screen.findByRole('button', { name: /Nueva Versión/ }));
    const input = await screen.findByLabelText('Comisión base de Computación');
    expect(input).toHaveValue(null);

    fireEvent.click(screen.getByRole('button', { name: /Guardar Nueva Versión/ }));
    expect(await screen.findByRole('status')).toHaveTextContent('Falta la comisión de: Computación');
    expect(api.post).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: '13' } });
    fireEvent.click(screen.getByRole('button', { name: /Guardar Nueva Versión/ }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    const [url, body] = api.post.mock.calls[0];
    expect(url).toBe('/comisiones/nueva-version');
    expect(body.comisiones_base).toEqual([
      { grupo_id: 1, comision_base: 12.5 },
      { grupo_id: 2, comision_base: 12.5 },
      { grupo_id: 14, comision_base: 13 },
    ]);
  });

  it('its % can be filled into the past versions', async () => {
    render(<PanelComisiones />);
    const input = await screen.findByLabelText('Comisión de Computación en versiones anteriores');
    fireEvent.change(input, { target: { value: '12.5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Completar versiones anteriores' }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/admin/grupos-comision/14/commission-rate', { commission_rate: 12.5 })
    );
  });
});
