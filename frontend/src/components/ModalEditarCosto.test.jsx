import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../services/api';
import ModalEditarCosto from './ModalEditarCosto';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), put: vi.fn() },
}));

const operacion = {
  metrica_id: 7,
  codigo_item: 'X-100',
  descripcion: 'Producto inventado',
  fecha: '2026-11-10',
  cantidad: 1,
  precio_unitario_sin_iva: 1000,
  costo_unitario: 500,
  costo_pesos_sin_iva: 500,
  costo_d_factor: 1.065, // the Costo D of its date, as the por fuera list sends it
};

describe('ModalEditarCosto (restored, vpf-operaciones S4)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValue({ data: {} });
  });

  it('saves the cost with the VARIOS markup on the same endpoint as before', async () => {
    api.put.mockResolvedValue({ data: {} });
    const onSave = vi.fn();
    const onClose = vi.fn();
    render(<ModalEditarCosto mostrar operacion={operacion} onClose={onClose} onSave={onSave} />);
    await userEvent.click(screen.getByRole('button', { name: 'Guardar Costo' }));
    expect(api.put).toHaveBeenCalledWith('/ventas-fuera-ml/metricas/7/costo', { costo_unitario: 500 * 1.065 });
    expect(onSave).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it('the old screen still starts from the VARIOS % of the pricing constants', async () => {
    api.get.mockImplementation((url) =>
      Promise.resolve({ data: url === '/pricing-constants/actual' ? { varios_porcentaje: 7.2 } : {} }),
    );
    api.put.mockResolvedValue({ data: {} });
    render(<ModalEditarCosto mostrar operacion={operacion} onClose={vi.fn()} onSave={vi.fn()} />);
    expect(await screen.findByDisplayValue('7.2')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Guardar Costo' }));
    expect(api.put.mock.calls[0][1].costo_unitario).toBeCloseTo(500 * 1.072, 6);
  });

  it('with guardarCosto, hands it the cost instead of the old PUT (vpf-operaciones S3e)', async () => {
    const guardarCosto = vi.fn().mockResolvedValue(undefined);
    const onSave = vi.fn();
    const onClose = vi.fn();
    render(
      <ModalEditarCosto mostrar operacion={operacion} onClose={onClose} onSave={onSave} guardarCosto={guardarCosto} />,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Guardar Costo' }));
    expect(guardarCosto).toHaveBeenCalledWith(500);
    expect(api.put).not.toHaveBeenCalled();
    expect(onSave).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it('with guardarCosto, a rejected save shows the same inline error and stays open', async () => {
    const guardarCosto = vi.fn().mockRejectedValue(new Error('boom'));
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const onClose = vi.fn();
    render(<ModalEditarCosto mostrar operacion={operacion} onClose={onClose} onSave={vi.fn()} guardarCosto={guardarCosto} />);
    await userEvent.click(screen.getByRole('button', { name: 'Guardar Costo' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Error al guardar el costo');
    expect(onClose).not.toHaveBeenCalled();
  });

  it('shows a save error inside the modal instead of a browser alert, and stays open', async () => {
    api.put.mockRejectedValue(new Error('boom'));
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    const onClose = vi.fn();
    vi.spyOn(console, 'error').mockImplementation(() => {});
    render(<ModalEditarCosto mostrar operacion={operacion} onClose={onClose} onSave={vi.fn()} />);
    await userEvent.click(screen.getByRole('button', { name: 'Guardar Costo' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Error al guardar el costo');
    expect(alertSpy).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  describe('Operaciones por Fuera (guardarCosto, owner L4)', () => {
    const sinCosto = { ...operacion, costo_unitario: 0, precio_final_sin_iva: 12000 };

    beforeEach(() => {
      api.get.mockImplementation((url) =>
        Promise.resolve({ data: url === '/pricing-constants/actual' ? { varios_porcentaje: 7.2 } : {} }),
      );
    });

    const abrir = (guardarCosto) =>
      render(<ModalEditarCosto mostrar operacion={sinCosto} onClose={vi.fn()} onSave={vi.fn()} guardarCosto={guardarCosto} />);

    it('the optional % starts at 0: 10000 typed -> 10000 saved, Costo D 10.650,00 shown live', async () => {
      const guardarCosto = vi.fn().mockResolvedValue(undefined);
      abrir(guardarCosto);
      const porcentaje = screen.getByLabelText(/Markup Costo \(%\)/);
      expect(porcentaje).toHaveValue(0);
      expect(screen.getByText(/opcional hasta la decisión de gerencia/i)).toBeInTheDocument();

      await userEvent.type(screen.getByLabelText(/Costo Unitario Total/), '10000');

      expect(screen.getByTestId('costo-guardado-preview')).toHaveTextContent('Se guarda $ 10.000,00 · Costo D $ 10.650,00');
      // The preview's profit uses Costo D like the list: 12000 - 10650 = 1350.
      expect(screen.getByText('Costo D Total:').parentElement).toHaveTextContent('$ 10.650');
      expect(screen.getByText('Ganancia:').parentElement).toHaveTextContent('$ 1.350');
      // No stray "0" from the hidden reset button (the original % is 0 here).
      expect(screen.queryByTitle('Restaurar markup original')).not.toBeInTheDocument();
      expect(porcentaje.parentElement.parentElement.textContent).not.toMatch(/\)0$/);
      await userEvent.click(screen.getByRole('button', { name: 'Guardar Costo' }));
      expect(guardarCosto).toHaveBeenCalledWith(10000);
    });

    it('a TN shipping line (sin_costo_d) takes the cost as is: no Costo D in the preview or the profit', async () => {
      render(
        <ModalEditarCosto mostrar operacion={{ ...sinCosto, sin_costo_d: true }} onClose={vi.fn()} onSave={vi.fn()} guardarCosto={vi.fn()} />,
      );
      await userEvent.type(screen.getByLabelText(/Costo Unitario Total/), '10000');

      expect(screen.getByTestId('costo-guardado-preview')).toHaveTextContent(/^Se guarda \$ 10\.000,00$/);
      expect(screen.getByText('Costo Total:').parentElement).toHaveTextContent('$ 10.000');
      expect(screen.getByText('Ganancia:').parentElement).toHaveTextContent('$ 2.000');
      expect(screen.queryByText(/Costo D x 1,065/)).not.toBeInTheDocument();
      expect(screen.getByText(/es un envío: va sin Costo D/)).toBeInTheDocument();
    });

    it('Costo D is the factor of the document date the list sends (admin constant), not a fixed 1,065', async () => {
      render(
        <ModalEditarCosto mostrar operacion={{ ...sinCosto, costo_d_factor: 1.08 }} onClose={vi.fn()} onSave={vi.fn()} guardarCosto={vi.fn()} />,
      );
      await userEvent.type(screen.getByLabelText(/Costo Unitario Total/), '10000');

      expect(screen.getByTestId('costo-guardado-preview')).toHaveTextContent('Se guarda $ 10.000,00 · Costo D $ 10.800,00');
      // 12000 - 10800 = 1200.
      expect(screen.getByText('Costo D Total:').parentElement).toHaveTextContent('$ 10.800');
      expect(screen.getByText('Ganancia:').parentElement).toHaveTextContent('$ 1.200');
      expect(screen.getByText(/Costo D x 1,08 \(% con fecha del panel de admin\)/)).toBeInTheDocument();
    });

    it('without the factor of its date there is no Costo D: an error, never a guessed 1,065', async () => {
      const { costo_d_factor: _sinFactor, ...sinFactor } = sinCosto;
      render(<ModalEditarCosto mostrar operacion={sinFactor} onClose={vi.fn()} onSave={vi.fn()} guardarCosto={vi.fn()} />);
      await userEvent.type(screen.getByLabelText(/Costo Unitario Total/), '10000');

      expect(screen.getByTestId('costo-guardado-preview')).toHaveTextContent('Se guarda $ 10.000,00');
      expect(screen.getByRole('alert')).toHaveTextContent('Costo D no disponible: falta el % de la fecha del comprobante');
      expect(screen.queryByText('Costo D Total:')).not.toBeInTheDocument();
      expect(screen.queryByText(/10\.650/)).not.toBeInTheDocument();
    });

    it('typing 7.2 -> 10720 saved, Costo D 11.416,80', async () => {
      const guardarCosto = vi.fn().mockResolvedValue(undefined);
      abrir(guardarCosto);
      await userEvent.type(screen.getByLabelText(/Costo Unitario Total/), '10000');
      const porcentaje = screen.getByLabelText(/Markup Costo \(%\)/);
      await userEvent.clear(porcentaje);
      await userEvent.type(porcentaje, '7.2');

      expect(screen.getByTestId('costo-guardado-preview')).toHaveTextContent('Se guarda $ 10.720,00 · Costo D $ 11.416,80');
      await userEvent.click(screen.getByRole('button', { name: 'Guardar Costo' }));
      expect(guardarCosto.mock.calls[0][0]).toBeCloseTo(10720, 6);
    });
  });
  describe('USD cost: FX of the invoice date (ventas-fuera-tc-historico)', () => {
    const actual = { moneda: 'USD', venta: 1480, fecha: '2026-11-29' };
    const conTc = (porFecha) =>
      api.get.mockImplementation((url) => {
        if (url.startsWith('/tipo-cambio/fecha/')) {
          return porFecha instanceof Error ? Promise.reject(porFecha) : Promise.resolve({ data: porFecha });
        }
        if (url === '/tipo-cambio/actual') return Promise.resolve({ data: actual });
        return Promise.resolve({ data: {} });
      });
    const abrirUsd = async () => {
      render(<ModalEditarCosto mostrar operacion={operacion} onClose={vi.fn()} onSave={vi.fn()} guardarCosto={vi.fn()} />);
      await userEvent.selectOptions(screen.getByLabelText('Moneda:'), 'USD');
    };

    it('prefills the BNA sell rate of the invoice date, still editable, and asks for that exact date', async () => {
      conTc({ moneda: 'USD', venta: 1450, fecha: '2026-11-10', fecha_solicitada: '2026-11-10' });
      await abrirUsd();
      const tc = screen.getByLabelText(/Tipo de Cambio \(USD\/ARS\)/);
      expect(await screen.findByDisplayValue('1450')).toBe(tc);
      expect(api.get).toHaveBeenCalledWith('/tipo-cambio/fecha/2026-11-10');
      // Date-only strings are shown as that calendar day, not shifted by the UTC parse.
      expect(screen.getByTestId('tc-aviso')).toHaveTextContent('TC BNA venta del 10/11/2026 (fecha de la factura)');
      await userEvent.clear(tc);
      await userEvent.type(tc, '1500');
      expect(tc).toHaveValue(1500);
    });

    it('without a rate that day, uses the closest previous day and says so', async () => {
      conTc({ moneda: 'USD', venta: 1440, fecha: '2026-11-07', fecha_solicitada: '2026-11-10' });
      await abrirUsd();
      expect(await screen.findByDisplayValue('1440')).toBeInTheDocument();
      expect(screen.getByTestId('tc-aviso')).toHaveTextContent(
        'No hay TC BNA del 10/11/2026: se usa el del 07/11/2026 (día anterior más cercano)',
      );
    });

    it('with no rate at all, leaves the FX empty with a message and never falls back to the current one', async () => {
      conTc({ error: 'No hay tipo de cambio disponible para esa fecha' });
      await abrirUsd();
      expect(await screen.findByTestId('tc-aviso')).toHaveTextContent(
        'No hay TC cargado para el 10/11/2026 ni días anteriores: ingresalo a mano',
      );
      expect(screen.getByLabelText(/Tipo de Cambio \(USD\/ARS\)/)).toHaveValue(null);
      await userEvent.clear(screen.getByLabelText(/Costo Unitario Total/));
      await userEvent.type(screen.getByLabelText(/Costo Unitario Total/), '100');
      expect(screen.getByRole('button', { name: 'Guardar Costo' })).toBeDisabled();
      // 100 USD without a FX is not 100 pesos: no "Se guarda" amount until the FX is typed.
      expect(screen.queryByTestId('costo-guardado-preview')).not.toBeInTheDocument();
      await userEvent.type(screen.getByLabelText(/Tipo de Cambio \(USD\/ARS\)/), '1400');
      expect(screen.getByTestId('costo-guardado-preview')).toHaveTextContent('Se guarda $ 140.000,00');
    });

    it('a failed lookup also leaves it empty with a message (no silent current rate)', async () => {
      vi.spyOn(console, 'error').mockImplementation(() => {});
      conTc(new Error('network'));
      await abrirUsd();
      expect(await screen.findByTestId('tc-aviso')).toHaveTextContent(
        'No se pudo traer el TC del 10/11/2026: ingresalo a mano',
      );
      expect(screen.getByLabelText(/Tipo de Cambio \(USD\/ARS\)/)).toHaveValue(null);
    });

    it('shows the current rate as a legend', async () => {
      conTc({ moneda: 'USD', venta: 1450, fecha: '2026-11-10', fecha_solicitada: '2026-11-10' });
      await abrirUsd();
      expect(await screen.findByTestId('tc-actual')).toHaveTextContent('TC actual (BNA venta, 29/11/2026): $ 1.480,00');
    });
  });
  describe('layout over the invoice side panel (ventas-fuera-tc-historico L2)', () => {
    it('renders as a dialog portaled to <body>, above the side panel and the top bar', () => {
      const { container } = render(
        <div data-testid="pagina">
          <ModalEditarCosto mostrar operacion={operacion} onClose={vi.fn()} onSave={vi.fn()} guardarCosto={vi.fn()} />
        </div>,
      );
      const dialogo = screen.getByRole('dialog', { name: 'Editar Costo de Operacion' });
      expect(dialogo).toHaveAttribute('aria-modal', 'true');
      // Out of the page's stacking context, so a fixed side panel or the top bar cannot cover it.
      expect(container.contains(dialogo)).toBe(false);
      expect(document.body.contains(dialogo)).toBe(true);
    });

    it('keeps Guardar / Cancelar in a footer outside the scrolling body', () => {
      render(<ModalEditarCosto mostrar operacion={operacion} onClose={vi.fn()} onSave={vi.fn()} guardarCosto={vi.fn()} />);
      const cuerpo = screen.getByTestId('costo-cuerpo');
      const pie = screen.getByTestId('costo-pie');
      expect(cuerpo).toContainElement(screen.getByLabelText(/Costo Unitario Total/));
      expect(cuerpo).not.toContainElement(screen.getByRole('button', { name: 'Guardar Costo' }));
      expect(pie).toContainElement(screen.getByRole('button', { name: 'Guardar Costo' }));
      expect(pie).toContainElement(screen.getByRole('button', { name: 'Cancelar' }));
    });
  });
});
