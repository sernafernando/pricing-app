/**
 * Tab "Padrón ARCA" (padron-propio-arca; owner 23/12: "hay que hacer el padrón propio"): the refresh switch, OFF by
 * default, its periods, and the partners that differ from ARCA. It never offers to change a condition. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import PadronArca from './PadronArca';
import { padronArcaAPI } from './padronArcaApi';

vi.mock('./padronArcaApi', () => ({
  padronArcaAPI: { estado: vi.fn(), guardar: vi.fn(), revisiones: vi.fn(), marcar: vi.fn() },
}));

const CONFIG = { enabled: false, ttl_days: 30, active_days: 90, updated_at: null, updated_by: null };
const ESTADO = {
  config: CONFIG,
  can_manage: true,
  can_see_customers: true,
  counts: { active: 6850, up_to_date: 6000, failed: 3, last_checked_at: '2026-12-23T05:00:00Z' },
  open_reviews: 1,
};
const FILA = {
  id: 7,
  partner_type: 'customer',
  partner_id: 1,
  name: 'Cliente Inventado',
  cuit: '20999999999',
  stored_condition: 'Responsable Monotributo',
  arca_condition: 'Responsable Inscripto',
  detected_at: '2026-12-23T05:00:00Z',
  status: 'open',
  reviewed_at: null,
  reviewed_by: null,
};
const lista = (items, total = items.length) => ({ data: { total, page: 1, page_size: 50, items } });

beforeEach(() => {
  vi.clearAllMocks();
  padronArcaAPI.estado.mockResolvedValue({ data: ESTADO });
  padronArcaAPI.revisiones.mockResolvedValue(lista([FILA]));
  padronArcaAPI.guardar.mockImplementation((config) => Promise.resolve({ data: { ...CONFIG, ...config } }));
  padronArcaAPI.marcar.mockResolvedValue({ data: {} });
});

describe('PadronArca', () => {
  it('starts OFF and turns on with the saved periods', async () => {
    render(<PadronArca />);
    const sw = await screen.findByRole('switch', { name: 'Consultar ARCA automáticamente' });
    expect(sw).toHaveAttribute('aria-checked', 'false');

    fireEvent.click(sw);

    await waitFor(() => expect(sw).toHaveAttribute('aria-checked', 'true'));
    expect(padronArcaAPI.guardar).toHaveBeenCalledWith({ enabled: true, ttl_days: 30, active_days: 90 });
  });

  it('saves the periods without touching the switch, only from 1 to 365', async () => {
    render(<PadronArca />);
    const dias = await screen.findByLabelText('Volver a consultar cada (días)');
    const guardar = screen.getByRole('button', { name: 'Guardar plazos' });
    expect(guardar).toBeDisabled();

    fireEvent.change(dias, { target: { value: '0' } });
    expect(guardar).toBeDisabled();
    fireEvent.change(dias, { target: { value: '15' } });
    fireEvent.click(guardar);

    await waitFor(() =>
      expect(padronArcaAPI.guardar).toHaveBeenCalledWith({ enabled: false, ttl_days: 15, active_days: 90 }),
    );
  });

  it('lists each difference with both conditions and marks it as reviewed', async () => {
    render(<PadronArca />);
    const tabla = await screen.findByRole('table', { name: 'Diferencias con ARCA' });
    const fila = within(tabla).getByRole('row', { name: /Cliente Inventado/ });
    expect(within(fila).getByText('20-99999999-9')).toBeInTheDocument();
    expect(within(fila).getByText('Responsable Monotributo')).toBeInTheDocument();
    expect(within(fila).getByText('Responsable Inscripto')).toBeInTheDocument();
    padronArcaAPI.revisiones.mockResolvedValue(lista([]));

    fireEvent.click(within(fila).getByRole('button', { name: 'Marcar revisada' }));

    expect(await screen.findByText('No hay diferencias pendientes.')).toBeInTheDocument();
    expect(padronArcaAPI.marcar).toHaveBeenCalledWith(7, 'reviewed');
  });

  it('filters by status and type from the first page', async () => {
    padronArcaAPI.revisiones.mockResolvedValue(lista([FILA], 120));
    render(<PadronArca />);
    fireEvent.click(await screen.findByRole('button', { name: 'Página siguiente' }));
    await waitFor(() =>
      expect(padronArcaAPI.revisiones).toHaveBeenLastCalledWith({ status: 'open', page: 2, page_size: 50 }),
    );

    fireEvent.change(screen.getByLabelText('Tipo'), { target: { value: 'supplier' } });

    await waitFor(() =>
      expect(padronArcaAPI.revisiones).toHaveBeenLastCalledWith({
        status: 'open',
        page: 1,
        page_size: 50,
        partner_type: 'supplier',
      }),
    );
  });

  it('keeps the filter chosen while a mark was being saved', async () => {
    let terminar;
    padronArcaAPI.marcar.mockReturnValue(new Promise((resolve) => (terminar = resolve)));
    render(<PadronArca />);
    fireEvent.click(await screen.findByRole('button', { name: 'Marcar revisada' }));
    fireEvent.change(screen.getByLabelText('Tipo'), { target: { value: 'supplier' } });
    await waitFor(() => expect(padronArcaAPI.revisiones).toHaveBeenCalledTimes(2));

    terminar({ data: {} });

    await waitFor(() => expect(padronArcaAPI.revisiones).toHaveBeenCalledTimes(3));
    expect(padronArcaAPI.revisiones).toHaveBeenLastCalledWith(
      expect.objectContaining({ partner_type: 'supplier', page: 1 }),
    );
  });

  it('reloads the list when the marked difference no longer exists', async () => {
    padronArcaAPI.marcar.mockRejectedValue({ response: { status: 404, data: { detail: 'Ya no está.' } } });
    render(<PadronArca />);
    const boton = await screen.findByRole('button', { name: 'Marcar revisada' });
    padronArcaAPI.revisiones.mockResolvedValue(lista([]));

    fireEvent.click(boton);

    await waitFor(() => expect(screen.queryByText('Cliente Inventado')).not.toBeInTheDocument());
  });

  it('goes back one page after marking the only row of the last page', async () => {
    padronArcaAPI.revisiones.mockResolvedValue(lista([FILA], 51));
    render(<PadronArca />);
    fireEvent.click(await screen.findByRole('button', { name: 'Página siguiente' }));
    await waitFor(() => expect(padronArcaAPI.revisiones).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2 })));

    fireEvent.click(screen.getByRole('button', { name: 'Marcar revisada' }));

    await waitFor(() => expect(padronArcaAPI.revisiones).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1 })));
  });

  it('is read-only without the permission, and says that customers are hidden', async () => {
    padronArcaAPI.estado.mockResolvedValue({ data: { ...ESTADO, can_manage: false, can_see_customers: false } });
    render(<PadronArca />);

    expect(await screen.findByRole('switch')).toBeDisabled();
    expect(await screen.findByRole('table')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Marcar revisada' })).not.toBeInTheDocument();
    expect(screen.getByText(/Ves solo proveedores/)).toBeInTheDocument();
  });

  it('shows the reason when a save fails', async () => {
    padronArcaAPI.guardar.mockRejectedValue({ response: { data: { detail: 'Sin permiso' } } });
    render(<PadronArca />);

    fireEvent.click(await screen.findByRole('switch'));

    expect(await screen.findByRole('alert')).toHaveTextContent('Sin permiso');
    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'false');
  });
});
