/**
 * Setup Markups > Configuración Global: Web Transferencia rounding and floor (odd/tasks/web-transf-congruente.md S5,
 * S6). Owner L2: "poner un campo donde seleccionar el redondeo en la pantalla de \"Setup Markups\"", "también
 * pongamos el piso". Missing settings read as today's behaviour: $10, floor off.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import WebTransfAjustes from './WebTransfAjustes';
import { CLAVE_PISO, CLAVE_PISO_ACTIVO, CLAVE_REDONDEO } from './webTransfAjustesClaves';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn() } }));

function guardados(valores) {
  api.get.mockImplementation((url) => {
    const clave = url.split('/').pop();
    return Promise.resolve({ data: { clave, valor: valores[clave] ?? 0 } });
  });
}

function renderAjustes() {
  const showToast = vi.fn();
  render(<WebTransfAjustes showToast={showToast} />);
  return showToast;
}

describe('WebTransfAjustes', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.put.mockResolvedValue({ data: { success: true } });
  });

  it('with nothing saved shows $10 rounding and the floor off', async () => {
    guardados({});
    renderAjustes();
    const redondeo = screen.getByRole('combobox', { name: 'Redondeo Web Transf.' });
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(3));
    expect(redondeo).toHaveValue('10');
    expect(screen.getByRole('checkbox', { name: 'Activar piso Web Transf.' })).not.toBeChecked();
    expect(screen.getByRole('textbox', { name: 'Piso Web Transf. %' })).toBeDisabled();
  });

  it('a setting that fails to load falls back to its default and the others still load (#2420 review)', async () => {
    api.get.mockImplementation((url) => {
      const clave = url.split('/').pop();
      if (clave === CLAVE_REDONDEO) return Promise.reject(new Error('down'));
      return Promise.resolve({ data: { clave, valor: { [CLAVE_PISO_ACTIVO]: 1, [CLAVE_PISO]: 8 }[clave] ?? 0 } });
    });
    const showToast = renderAjustes();
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Activar piso Web Transf.' })).toBeChecked());
    expect(screen.getByRole('textbox', { name: 'Piso Web Transf. %' })).toHaveValue('8');
    expect(screen.getByRole('combobox', { name: 'Redondeo Web Transf.' })).toHaveValue('10');
    expect(showToast).toHaveBeenCalledWith('No se pudo leer un ajuste Web Transf.: se muestra el valor por defecto', 'error');
  });

  it('shows the saved rounding and floor', async () => {
    guardados({ [CLAVE_REDONDEO]: 100, [CLAVE_PISO_ACTIVO]: 1, [CLAVE_PISO]: 8 });
    renderAjustes();
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Redondeo Web Transf.' })).toHaveValue('100'));
    expect(screen.getByRole('checkbox', { name: 'Activar piso Web Transf.' })).toBeChecked();
    expect(screen.getByRole('textbox', { name: 'Piso Web Transf. %' })).toHaveValue('8');
  });

  it('offers $1, $10, $100 and $1.000 and saves the chosen step', async () => {
    guardados({});
    const user = userEvent.setup();
    const showToast = renderAjustes();
    const redondeo = screen.getByRole('combobox', { name: 'Redondeo Web Transf.' });
    expect([...redondeo.options].map((o) => o.textContent)).toEqual(['A $1', 'A $10', 'A $100', 'A $1.000']);

    await user.selectOptions(redondeo, '1000');

    expect(api.put).toHaveBeenCalledWith(`/markups-tienda/config/${CLAVE_REDONDEO}`, { valor: 1000 });
    await waitFor(() =>
      expect(showToast).toHaveBeenCalledWith('Redondeo guardado: se recalculan los precios Web Transf.', 'success'),
    );
  });

  it('a rejected rounding goes back to the previous one and shows the reason', async () => {
    guardados({});
    api.put.mockRejectedValue({ response: { data: { detail: 'Redondeo inválido' } } });
    const user = userEvent.setup();
    const showToast = renderAjustes();
    const redondeo = screen.getByRole('combobox', { name: 'Redondeo Web Transf.' });
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(3));

    await user.selectOptions(redondeo, '100');

    await waitFor(() => expect(redondeo).toHaveValue('10'));
    expect(showToast).toHaveBeenCalledWith('Redondeo inválido', 'error');
  });

  it('activates the floor and saves its percentage', async () => {
    guardados({});
    const user = userEvent.setup();
    renderAjustes();
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(3));

    await user.click(screen.getByRole('checkbox', { name: 'Activar piso Web Transf.' }));
    expect(api.put).toHaveBeenCalledWith(`/markups-tienda/config/${CLAVE_PISO_ACTIVO}`, { valor: 1 });

    const piso = screen.getByRole('textbox', { name: 'Piso Web Transf. %' });
    await waitFor(() => expect(piso).toBeEnabled());
    await user.clear(piso);
    await user.type(piso, '7,5{Enter}');

    await waitFor(() => expect(api.put).toHaveBeenCalledWith(`/markups-tienda/config/${CLAVE_PISO}`, { valor: 7.5 }));
  });

  it('an unreadable floor is not sent', async () => {
    guardados({ [CLAVE_PISO_ACTIVO]: 1 });
    const user = userEvent.setup();
    const showToast = renderAjustes();
    const piso = screen.getByRole('textbox', { name: 'Piso Web Transf. %' });
    await waitFor(() => expect(piso).toBeEnabled());

    await user.clear(piso);
    await user.type(piso, 'abc{Enter}');

    expect(showToast).toHaveBeenCalledWith('Ingresá un valor válido', 'error');
    expect(api.put).not.toHaveBeenCalled();
  });
});
