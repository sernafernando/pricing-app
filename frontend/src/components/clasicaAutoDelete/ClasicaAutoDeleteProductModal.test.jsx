/** Per-product override of the automatic Clásica price deletion (clasica-auto-delete S1-S3). */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ClasicaAutoDeleteProductModal from './ClasicaAutoDeleteProductModal';
import { clasicaAutoDeleteAPI } from '../../services/api';

vi.mock('../../services/api', () => ({
  default: {},
  clasicaAutoDeleteAPI: { getProduct: vi.fn(), getSettings: vi.fn(), saveProduct: vi.fn(), restore: vi.fn() },
}));

let granted = () => true;
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (code) => granted(code) }) }));

const DELETION = {
  id: 9,
  item_id: 55,
  codigo: 'COD-9',
  descripcion: 'Producto inventado',
  deleted_at: '2026-12-01T10:00:00Z',
  source: 'auto',
  action: 'safety_markup',
  reasons: ['paused'],
  previous_price: 2000,
  previous_markup: 30,
  kept_markup: 5,
  kept_markup_source: 'safety',
  average_sales_count: null,
  deleted_by_name: null,
  restored_at: null,
  restored_by_name: null,
  can_restore: true,
};

const STATE = {
  item_id: 55,
  override: { stock_days: 10, paused_days: null, action: null, safety_markup: null },
  effective: { stock_days: 10, paused_days: 45, unchanged_days: 30, action: 'delete', safety_markup: 8 },
  last_deletion: DELETION,
};


const renderModal = (props = {}) =>
  render(<ClasicaAutoDeleteProductModal itemId={55} descripcion="Producto inventado" onClose={vi.fn()} {...props} />);

beforeEach(() => {
  vi.clearAllMocks();
  granted = () => true;
  clasicaAutoDeleteAPI.getProduct.mockResolvedValue({ data: STATE });
  clasicaAutoDeleteAPI.getSettings.mockResolvedValue({
    data: { stock_days: 30, paused_days: 45, unchanged_days: 30, action: 'delete', safety_markup: 8 },
  });
  clasicaAutoDeleteAPI.saveProduct.mockImplementation((id, body) => Promise.resolve({ data: { ...STATE, override: body } }));
});

describe('ClasicaAutoDeleteProductModal', () => {
  it('shows the override and the effective value as placeholder of an empty field', async () => {
    renderModal();
    expect(await screen.findByLabelText('Días sin stock (N)')).toHaveValue(10);
    const paused = screen.getByLabelText('Días con todas las publicaciones pausadas (N1)');
    expect(screen.getByText(/salvo que alguien haya guardado el precio después de la pausa/)).toBeInTheDocument();
    expect(paused).toHaveValue(null);
    expect(paused).toHaveAttribute('placeholder', 'Global: 45');
    expect(screen.getByLabelText('Días sin variación de precio (N2, 0 = no borrar)')).toHaveAttribute('placeholder', 'Global: 30');
  });

  it('sends null for an empty field (use global) and the typed value otherwise', async () => {
    renderModal();
    await screen.findByLabelText('Días sin stock (N)');
    fireEvent.change(screen.getByLabelText('Días sin stock (N)'), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText('Días con todas las publicaciones pausadas (N1)'), { target: { value: '12' } });
    fireEvent.change(screen.getByLabelText('Días sin variación de precio (N2, 0 = no borrar)'), { target: { value: '90' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(clasicaAutoDeleteAPI.saveProduct).toHaveBeenCalledWith(55, {
        stock_days: null,
        paused_days: 12,
        unchanged_days: 90,
        action: null,
        safety_markup: null,
      }),
    );
  });

  it('refuses a negative safety markup before calling the API', async () => {
    renderModal();
    const markup = await screen.findByLabelText('Markup de seguridad (%)');
    expect(markup).toHaveAttribute('min', '0');
    fireEvent.change(markup, { target: { value: '-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    expect(await screen.findByText('El markup de seguridad no puede ser negativo.')).toBeInTheDocument();
    expect(clasicaAutoDeleteAPI.saveProduct).not.toHaveBeenCalled();
  });

  it('keeps the safety markup editable whatever the action is', async () => {
    renderModal();
    const markup = await screen.findByLabelText('Markup de seguridad (%)');
    expect(markup).toBeEnabled();
    fireEvent.change(markup, { target: { value: '12' } });
    expect(markup).toHaveValue(12);
  });

  it('says in the action labels that the price is set at the markup', async () => {
    renderModal();
    expect(await screen.findByRole('option', { name: 'Borrar y poner precio con markup de seguridad' })).toBeInTheDocument();
  });

  it('shows Restaurar disabled with the reason when the last deletion cannot be restored', async () => {
    clasicaAutoDeleteAPI.getProduct.mockResolvedValue({
      data: {
        ...STATE,
        last_deletion: { ...DELETION, can_restore: false, restore_blocked_reason: 'El producto sigue sin stock.' },
      },
    });
    renderModal();
    expect(await screen.findByText('El producto sigue sin stock.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Restaurar' })).toBeDisabled();
  });

  it('shows the last deletion and restores it', async () => {
    clasicaAutoDeleteAPI.restore.mockResolvedValue({ data: { ...DELETION, can_restore: false } });
    renderModal();
    expect(await screen.findByText(/Publicaciones pausadas/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Restaurar' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Sí, restaurar' }));
    await waitFor(() => expect(clasicaAutoDeleteAPI.restore).toHaveBeenCalledWith(9));
  });

  it('tells the caller after a restore, not when it fails', async () => {
    const onRestored = vi.fn();
    clasicaAutoDeleteAPI.restore.mockRejectedValueOnce({ response: { status: 409, data: { detail: 'Ya tiene precio' } } });
    clasicaAutoDeleteAPI.restore.mockResolvedValue({ data: {} });
    renderModal({ onRestored });
    for (const calls of [0, 1]) {
      fireEvent.click(await screen.findByRole('button', { name: 'Restaurar' }));
      fireEvent.click(await screen.findByRole('button', { name: 'Sí, restaurar' }));
      await waitFor(() => expect(clasicaAutoDeleteAPI.restore).toHaveBeenCalledTimes(calls + 1));
      await waitFor(() => expect(onRestored).toHaveBeenCalledTimes(calls));
    }
  });

  it('links to the log filtered by the product, only for who may open Administración', async () => {
    const { unmount } = renderModal();
    expect(await screen.findByRole('link', { name: 'Ver borrados' })).toHaveAttribute(
      'href',
      '/admin?tab=borrado-clasica&buscar=codigo%3ACOD-9',
    );
    unmount();
    granted = (code) => code !== 'admin.ver_panel';
    renderModal();
    await screen.findByText('Último borrado');
    expect(screen.queryByRole('link', { name: 'Ver borrados' })).not.toBeInTheDocument();
  });

  it('Escape closes the confirmation first, then the modal', async () => {
    const onClose = vi.fn();
    renderModal({ onClose });
    fireEvent.click(await screen.findByRole('button', { name: 'Restaurar' }));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByText('Confirmar restauración')).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('shows the 409 detail when the restore conflicts', async () => {
    clasicaAutoDeleteAPI.restore.mockRejectedValue({ response: { status: 409, data: { detail: 'Ya tiene precio' } } });
    renderModal();
    fireEvent.click(await screen.findByRole('button', { name: 'Restaurar' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Sí, restaurar' }));
    expect(await screen.findByText('Ya tiene precio')).toBeInTheDocument();
  });
});
