/**
 * Commission groups (owner 18/12): creating one asks for its % ("Error al crear grupo" before), and a group can be
 * renamed ("un editor de nombre de grupo que hoy no tiene"). Invented data.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import PanelSubcategorias from './PanelSubcategorias';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() } }));

const GRUPOS = [{ id: 4, nombre: 'Grupo 4', descripcion: null, activo: true, cantidad_subcategorias: 3 }];

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url) => {
    if (url === '/admin/grupos-comision') return { data: GRUPOS };
    if (url === '/admin/subcategorias-categorias') return { data: { categorias: [] } };
    if (url === '/comisiones/vigente') return { data: { comisiones_base: [] } };
    return { data: [] };
  });
  api.post.mockResolvedValue({ data: {} });
  api.patch.mockResolvedValue({ data: {} });
});

describe('commission groups', () => {
  it('creating a group sends its %', async () => {
    render(<PanelSubcategorias />);
    fireEvent.click(await screen.findByRole('button', { name: /Nuevo Grupo/ }));
    fireEvent.change(screen.getByPlaceholderText('Nombre del grupo'), { target: { value: 'Computación' } });
    fireEvent.change(screen.getByLabelText('Comisión del grupo (%)'), { target: { value: '12.5' } });
    fireEvent.keyDown(screen.getByLabelText('Comisión del grupo (%)'), { key: 'Enter' });
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/admin/grupos-comision', {
        nombre: 'Computación',
        descripcion: null,
        commission_rate: 12.5,
      })
    );
  });

  it('a group is renamed inline, trimmed; a blank name is not sent', async () => {
    render(<PanelSubcategorias />);
    fireEvent.click(await screen.findByRole('button', { name: 'Renombrar Grupo 4' }));
    const input = screen.getByLabelText('Nombre del grupo 4');
    fireEvent.change(input, { target: { value: '   ' } });
    expect(screen.getByRole('button', { name: 'Guardar nombre' })).toBeDisabled();

    fireEvent.change(input, { target: { value: '  Notebooks  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar nombre' }));
    await waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/admin/grupos-comision/4', { nombre: 'Notebooks' })
    );
  });
});
