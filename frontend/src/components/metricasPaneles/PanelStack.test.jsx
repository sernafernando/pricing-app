import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import api from '../../services/api';
import usePanelLayout, { SAVE_DELAY_MS } from './usePanelLayout';
import PanelStack, { PanelesPicker } from './PanelStack';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));

const PANELS = [
  { id: 'filtros', label: 'Filtros' },
  { id: 'kpis', label: 'Resumen' },
  { id: 'tabla', label: 'Tablero' },
];

function Screen({ sinResumen = false }) {
  const paneles = usePanelLayout('paneles_metricas', PANELS);
  return (
    <>
      <PanelesPicker paneles={paneles} />
      <PanelStack
        paneles={paneles}
        items={[
          { id: 'filtros', label: 'Filtros', node: <p>contenido filtros</p> },
          { id: 'kpis', label: 'Resumen', node: sinResumen ? null : <p>contenido resumen</p> },
          { id: 'tabla', label: 'Tablero', node: <p>contenido tablero</p> },
        ]}
      />
    </>
  );
}

const order = () => [...document.querySelectorAll('[data-panel]')].map((el) => el.dataset.panel);
const lastSave = () => api.put.mock.calls.at(-1);

describe('PanelStack (metricas-auditoria S7)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue({ data: { columns: null, preset_activo_id: null } });
    api.put.mockResolvedValue({ data: {} });
  });

  it('shows the user saved order, removed and folded panels', async () => {
    api.get.mockResolvedValue({
      data: { columns: { order: ['tabla', 'kpis', 'filtros'], visibility: { kpis: false }, plegados: ['filtros'] } },
    });
    render(<Screen />);
    await waitFor(() => expect(order()).toEqual(['tabla', 'filtros']));
    expect(api.get).toHaveBeenCalledWith('/ml-publications/layouts/paneles_metricas');
    expect(screen.queryByText('contenido filtros')).not.toBeInTheDocument();
    expect(screen.getByText('contenido tablero')).toBeInTheDocument();
  });

  it('moves, folds and removes a panel and saves it for the user', async () => {
    const user = userEvent.setup();
    render(<Screen />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: 'Bajar Filtros' }));
    expect(order()).toEqual(['kpis', 'filtros', 'tabla']);
    await user.click(screen.getByRole('button', { name: 'Ocultar Resumen' }));
    expect(screen.queryByText('contenido resumen')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mostrar Resumen' })).toHaveAttribute('aria-expanded', 'false');
    await user.click(screen.getByRole('button', { name: 'Quitar Tablero' }));
    expect(order()).toEqual(['kpis', 'filtros']);
    await waitFor(() =>
      expect(lastSave()).toEqual([
        '/ml-publications/layouts/paneles_metricas',
        {
          columns: {
            visibility: { kpis: true, filtros: true, tabla: false },
            order: ['kpis', 'filtros', 'tabla'],
            plegados: ['kpis'],
          },
          preset_activo_id: null,
        },
      ]),
    );
    // One save after the last change, not one per click.
    expect(api.put).toHaveBeenCalledTimes(1);
  });

  it('brings a removed panel back from "Paneles" and "Restablecer" returns to the defaults', async () => {
    const user = userEvent.setup();
    api.get.mockResolvedValue({ data: { columns: { order: ['tabla', 'kpis', 'filtros'], visibility: { kpis: false } } } });
    render(<Screen />);
    await waitFor(() => expect(order()).toEqual(['tabla', 'filtros']));
    await user.click(screen.getByRole('button', { name: /Paneles/ }));
    const group = screen.getByRole('group', { name: 'Elegir y ordenar paneles' });
    await user.click(within(group).getByRole('checkbox', { name: /Resumen/ }));
    expect(order()).toEqual(['tabla', 'kpis', 'filtros']);
    await user.click(within(group).getByRole('button', { name: /Restablecer/ }));
    expect(order()).toEqual(['filtros', 'kpis', 'tabla']);
    await waitFor(() => expect(lastSave()?.[1]).toEqual({ columns: null, preset_activo_id: null }));
  });

  it('gives no place to a panel the screen does not show now, and moves past it', async () => {
    const user = userEvent.setup();
    render(<Screen sinResumen />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(order()).toEqual(['filtros', 'tabla']);
    expect(screen.getByRole('button', { name: 'Subir Filtros' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Bajar Tablero' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Bajar Filtros' }));
    expect(order()).toEqual(['tabla', 'filtros']);
  });

  it('keeps the defaults when the saved layout cannot be read', async () => {
    api.get.mockRejectedValue(new Error('offline'));
    render(<Screen />);
    await act(() => new Promise((resolve) => setTimeout(resolve, SAVE_DELAY_MS / 10)));
    expect(order()).toEqual(['filtros', 'kpis', 'tabla']);
  });
});
