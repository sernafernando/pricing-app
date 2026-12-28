/** Admin → Borrado Clásica (clasica-auto-delete S1-S4): global criteria form and the undoable deletion list. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import ClasicaAutoDeletePanel from './ClasicaAutoDeletePanel';
import { reasonsLabel } from './clasicaAutoDelete';
import { clasicaAutoDeleteAPI } from '../../services/api';

vi.mock('../../services/api', () => ({
  default: {},
  clasicaAutoDeleteAPI: {
    getSettings: vi.fn(),
    saveSettings: vi.fn(),
    listDeletions: vi.fn(),
    restore: vi.fn(),
  },
}));

const SETTINGS = {
  stock_days: 30,
  paused_days: 45,
  unchanged_days: 60,
  action: 'delete',
  safety_markup: 10,
  updated_at: null,
  updated_by_name: null,
};

const DELETION = {
  id: 7,
  item_id: 123,
  codigo: 'COD-1',
  descripcion: 'Producto inventado',
  deleted_at: '2026-12-01T10:00:00Z',
  source: 'auto',
  action: 'average_markup',
  reasons: ['no_stock', 'paused'],
  previous_price: 1000,
  previous_markup: 25,
  kept_markup: 12.5,
  kept_markup_source: 'average',
  average_sales_count: 8,
  deleted_by_name: null,
  restored_at: null,
  restored_by_name: null,
  can_restore: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  clasicaAutoDeleteAPI.getSettings.mockResolvedValue({ data: SETTINGS });
  clasicaAutoDeleteAPI.saveSettings.mockImplementation((body) => Promise.resolve({ data: { ...SETTINGS, ...body } }));
  clasicaAutoDeleteAPI.listDeletions.mockResolvedValue({ data: { items: [DELETION], total: 1, page: 1, page_size: 50 } });
});

describe('ClasicaAutoDeletePanel', () => {
  it('loads the settings and shows the help line', async () => {
    render(<ClasicaAutoDeletePanel />);
    expect(await screen.findByDisplayValue('30')).toBeInTheDocument();
    expect(screen.getByLabelText('Días con todas las publicaciones pausadas (N1)')).toHaveValue(45);
    expect(screen.getByLabelText('Días sin variación de precio (N2, 0 = no borrar)')).toHaveValue(60);
    expect(screen.getByText(/Se borra el precio Clásica cuando el producto lleva N días sin stock O/)).toBeInTheDocument();
    expect(screen.getByText(/O el precio no varía en N2 días/)).toBeInTheDocument();
    expect(screen.getByText(/salvo que alguien haya guardado el precio después de la pausa/)).toBeInTheDocument();
  });

  it('keeps the safety markup editable whatever the action is (products can override the action)', async () => {
    render(<ClasicaAutoDeletePanel />);
    const markup = await screen.findByLabelText('Markup de seguridad (%)');
    expect(markup).toBeEnabled();
    fireEvent.change(screen.getByLabelText('Acción'), { target: { value: 'safety_markup' } });
    expect(markup).toBeEnabled();
  });

  it('labels the actions as setting the price at the markup', async () => {
    render(<ClasicaAutoDeletePanel />);
    expect(await screen.findByRole('option', { name: 'Borrar y poner precio con markup promedio (últimas 10 operaciones en Clásica)' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Borrar y poner precio con markup de seguridad' })).toBeInTheDocument();
  });

  it('shows a disabled Restaurar with the reason when the deletion cannot be restored', async () => {
    clasicaAutoDeleteAPI.listDeletions.mockResolvedValue({
      data: {
        items: [{ ...DELETION, can_restore: false, restore_blocked_reason: 'El producto sigue sin stock.' }],
        total: 1, page: 1, page_size: 50,
      },
    });
    render(<ClasicaAutoDeletePanel />);
    expect(await screen.findAllByText('El producto sigue sin stock.')).not.toHaveLength(0);
    const button = screen.getByRole('button', { name: 'Restaurar' });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute('title', 'El producto sigue sin stock.');
  });

  it('saves the form through PUT with numeric values', async () => {
    render(<ClasicaAutoDeletePanel />);
    const days = await screen.findByLabelText('Días sin stock (N)');
    fireEvent.change(days, { target: { value: '20' } });
    fireEvent.change(screen.getByLabelText('Días sin variación de precio (N2, 0 = no borrar)'), { target: { value: '0' } });
    fireEvent.change(screen.getByLabelText('Acción'), { target: { value: 'safety_markup' } });
    fireEvent.change(screen.getByLabelText('Markup de seguridad (%)'), { target: { value: '7.5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(clasicaAutoDeleteAPI.saveSettings).toHaveBeenCalledWith({
        stock_days: 20,
        paused_days: 45,
        unchanged_days: 0,
        action: 'safety_markup',
        safety_markup: 7.5,
      }),
    );
  });

  it('refuses a negative safety markup before calling the API', async () => {
    render(<ClasicaAutoDeletePanel />);
    const markup = await screen.findByLabelText('Markup de seguridad (%)');
    expect(markup).toHaveAttribute('min', '0');
    fireEvent.change(markup, { target: { value: '-5' } });
    fireEvent.submit(markup.closest('form'));
    expect(await screen.findByText('El markup de seguridad no puede ser negativo.')).toBeInTheDocument();
    expect(clasicaAutoDeleteAPI.saveSettings).not.toHaveBeenCalled();
  });

  it('shows the backend error when saving is forbidden', async () => {
    clasicaAutoDeleteAPI.saveSettings.mockRejectedValue({ response: { status: 403, data: { detail: 'Solo administradores' } } });
    render(<ClasicaAutoDeletePanel />);
    await screen.findByLabelText('Días sin stock (N)');
    fireEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    expect(await screen.findByText('Solo administradores')).toBeInTheDocument();
  });

  it('names the unchanged-price reason', () => {
    expect(reasonsLabel(['no_stock', 'unchanged'])).toBe('Sin stock y Precio sin variación');
  });

  it('lists the deletions with reason, source and kept markup, only unrestored by default', async () => {
    render(<ClasicaAutoDeletePanel />);
    const row = await screen.findByRole('row', { name: /COD-1/ });
    expect(within(row).getByText('Automático')).toBeInTheDocument();
    expect(within(row).getByText('Sin stock y Publicaciones pausadas')).toBeInTheDocument();
    expect(within(row).getByText(/promedio de 8 ventas/)).toBeInTheDocument();
    expect(clasicaAutoDeleteAPI.listDeletions).toHaveBeenCalledWith({ page: 1, page_size: 50, only_active: true });
    fireEvent.click(screen.getByLabelText('Solo sin restaurar'));
    await waitFor(() =>
      expect(clasicaAutoDeleteAPI.listDeletions).toHaveBeenLastCalledWith({ page: 1, page_size: 50, only_active: false }),
    );
  });

  it('searches the log on the server, from the first page, and says how many it found', async () => {
    clasicaAutoDeleteAPI.listDeletions.mockResolvedValue({ data: { items: [DELETION], total: 120, page: 1, page_size: 50 } });
    render(<ClasicaAutoDeletePanel />);
    fireEvent.click(await screen.findByRole('button', { name: 'Siguiente' }));
    await waitFor(() => expect(clasicaAutoDeleteAPI.listDeletions).toHaveBeenLastCalledWith({ page: 2, page_size: 50, only_active: true }));

    clasicaAutoDeleteAPI.listDeletions.mockResolvedValue({ data: { items: [], total: 0, page: 1, page_size: 50 } });
    fireEvent.change(screen.getByRole('searchbox', { name: 'Buscar en los precios borrados' }), { target: { value: ' 779123 ' } });

    await waitFor(() =>
      expect(clasicaAutoDeleteAPI.listDeletions).toHaveBeenLastCalledWith({ page: 1, page_size: 50, only_active: true, search: '779123' }),
    );
    expect(await screen.findByText('Ningún precio borrado coincide con la búsqueda')).toBeInTheDocument();
    expect(screen.getByText('0 borrados')).toBeInTheDocument();
  });

  it('a pending or failed read shows no count, and drops the rows of the search before', async () => {
    let fail;
    clasicaAutoDeleteAPI.listDeletions.mockImplementation(({ search }) =>
      search
        ? new Promise((_, reject) => {
            fail = reject;
          })
        : Promise.resolve({ data: { items: [DELETION], total: 1 } }),
    );
    render(<ClasicaAutoDeletePanel />);
    expect(screen.queryByText(/\d+ borrados?$/)).not.toBeInTheDocument();
    await screen.findByText('1 borrado');

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'otro' } });
    await waitFor(() => expect(fail).toBeDefined());
    await act(async () => fail({ response: { status: 500, data: {} } }));

    expect(screen.queryByText(/\d+ borrados?$/)).not.toBeInTheDocument();
    expect(screen.queryByRole('row', { name: /COD-1/ })).not.toBeInTheDocument();
    expect(screen.queryByText('Ningún precio borrado coincide con la búsqueda')).not.toBeInTheDocument();
  });

  it('opened from a product, starts on its deletions, the restored ones included', async () => {
    render(<ClasicaAutoDeletePanel initialSearch="COD-1" />);
    await screen.findByRole('row', { name: /COD-1/ });
    expect(clasicaAutoDeleteAPI.listDeletions).toHaveBeenCalledTimes(1);
    expect(clasicaAutoDeleteAPI.listDeletions).toHaveBeenCalledWith({ page: 1, page_size: 50, only_active: false, search: 'COD-1' });
    expect(screen.getByLabelText('Solo sin restaurar')).not.toBeChecked();
  });

  it('a slow answer to an older search does not replace the newer rows', async () => {
    let answerOld;
    clasicaAutoDeleteAPI.listDeletions.mockImplementation(({ search }) =>
      search
        ? Promise.resolve({ data: { items: [{ ...DELETION, codigo: 'NUEVO' }], total: 1 } })
        : new Promise((resolve) => {
            answerOld = resolve;
          }),
    );
    render(<ClasicaAutoDeletePanel />);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'nuevo' } });
    await screen.findByRole('row', { name: /NUEVO/ });

    await act(async () => answerOld({ data: { items: [{ ...DELETION, codigo: 'VIEJO' }], total: 1 } }));

    expect(screen.queryByRole('row', { name: /VIEJO/ })).not.toBeInTheDocument();
    expect(screen.getByRole('row', { name: /NUEVO/ })).toBeInTheDocument();
  });

  it('says the safety markup replaced an average without Clásica sales', async () => {
    clasicaAutoDeleteAPI.listDeletions.mockResolvedValue({
      data: {
        items: [{ ...DELETION, kept_markup: 20, kept_markup_source: 'safety', average_sales_count: 0 }],
        total: 1,
        page: 1,
        page_size: 50,
      },
    });
    render(<ClasicaAutoDeletePanel />);
    const row = await screen.findByRole('row', { name: /COD-1/ });
    expect(within(row).getByText(/seguridad: sin ventas en Clásica/)).toBeInTheDocument();
  });

  it('restores a deletion after confirming', async () => {
    clasicaAutoDeleteAPI.restore.mockResolvedValue({ data: { ...DELETION, can_restore: false, restored_at: '2026-12-02T10:00:00Z' } });
    render(<ClasicaAutoDeletePanel />);
    fireEvent.click(await screen.findByRole('button', { name: 'Restaurar' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Sí, restaurar' }));
    await waitFor(() => expect(clasicaAutoDeleteAPI.restore).toHaveBeenCalledWith(7));
  });

  it('shows the 409 detail when the restore conflicts', async () => {
    clasicaAutoDeleteAPI.restore.mockRejectedValue({ response: { status: 409, data: { detail: 'El producto ya tiene un precio nuevo' } } });
    render(<ClasicaAutoDeletePanel />);
    fireEvent.click(await screen.findByRole('button', { name: 'Restaurar' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Sí, restaurar' }));
    expect(await screen.findByText('El producto ya tiene un precio nuevo')).toBeInTheDocument();
  });
});
