/**
 * "Envío a GBP" in the "Pedidos" tab (tn-pedidos-gbp S1, S2, S7; owner 22/12: "ponele un switch al p3"): the switch
 * that lets Pricing create the Tienda Nube orders in GBP, OFF by default. Only a user with
 * `tienda_nube.enviar_pedidos_gbp` can change it; every change is listed with who made it. Invented data.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import EnvioGbp from './EnvioGbp';
import { envioGbpAPI } from './envioGbpApi';

vi.mock('./envioGbpApi', () => ({
  envioGbpAPI: { estado: vi.fn(), guardar: vi.fn(), cambios: vi.fn(), comparacion: vi.fn() },
}));

const APAGADO = { enabled: false, only_orders: [], send_from: null, updated_at: null, updated_by: null };
const ESTADO = {
  config: APAGADO,
  puede_cambiar: true,
  canal_configurado: true,
  counts: { sending: 0, created: 1, uncertain: 1, failed: 0, gbp_exists: 0 },
  filas: [
    { tn_order_id: 12, number: 502, state: 'uncertain', soh_id: null, error: 'PedidoIncierto', attempts: 1 },
    { tn_order_id: 11, number: 501, state: 'created', soh_id: 7101, error: null, attempts: 1 },
    { tn_order_id: 13, number: 503, state: 'failed', soh_id: null, error: 'sin_persona_arca', attempts: 0 },
    { tn_order_id: 15, number: 505, state: 'failed', soh_id: null, error: 'PedidoRechazado -5', attempts: 1 },
    { tn_order_id: 16, number: 506, state: 'failed', soh_id: null, error: 'gbp_incierto', attempts: 1 },
    { tn_order_id: 14, number: 504, state: 'created', soh_id: 7104, error: 'follow_up_expired', attempts: 1 },
  ],
};
const COMPARACION = {
  total: 3,
  por_estado: { match: 1, diff: 1, gbp_missing: 1, pending: 0, review: 0 },
  periodos: [
    { nombre: 'antes_30_11', total: 1, por_estado: { match: 0, diff: 0, gbp_missing: 1, pending: 0, review: 0 } },
    { nombre: 'desde_30_11', total: 2, por_estado: { match: 1, diff: 1, gbp_missing: 0, pending: 0, review: 0 } },
  ],
  campos: [{ campo: 'seller', iguales: 1, explicadas: 0, sin_explicar: 1 }],
  sin_explicar: [{ tn_order_id: 3, number: 3003, tn_created_at: '2026-12-15T15:00:00Z', campos: ['seller'] }],
};

beforeEach(() => {
  vi.clearAllMocks();
  envioGbpAPI.estado.mockResolvedValue({ data: ESTADO });
  envioGbpAPI.cambios.mockResolvedValue({ data: [] });
  envioGbpAPI.comparacion.mockResolvedValue({ data: COMPARACION });
});

describe('EnvioGbp', () => {
  it('shows the switch OFF and the send rows with their GBP order', async () => {
    render(<EnvioGbp />);

    const sw = await screen.findByRole('switch', { name: /Crear los pedidos en GBP/ });
    expect(sw).toHaveAttribute('aria-checked', 'false');
    const tabla = screen.getByRole('table', { name: 'Envíos a GBP' });
    expect(within(tabla).getByText('#502')).toBeInTheDocument();
    expect(within(tabla).getByText('Sin confirmar')).toBeInTheDocument();
    expect(within(tabla).getByText(/GBP no contestó claro: se confirma/)).toBeInTheDocument();
    expect(within(tabla).getByText('ARCA no conoce ese CUIT: cargar el cliente a mano')).toBeInTheDocument();
    expect(within(tabla).getByText(/fallaron 5 veces: revisar a mano en GBP/)).toBeInTheDocument();
    expect(within(tabla).getByText('GBP rechazó el pedido (código -5)')).toBeInTheDocument();
    expect(within(tabla).getByText(/no contestó claro al crear el cliente/)).toBeInTheDocument();
    expect(within(tabla).getByText('7101')).toBeInTheDocument();
  });

  it('turning it on asks for confirmation and saves it with the allowlist', async () => {
    envioGbpAPI.guardar.mockResolvedValue({
      data: { ...APAGADO, enabled: true, only_orders: [2153740201], send_from: '2026-12-22T15:00:00Z', updated_by: 'Ana' },
    });
    render(<EnvioGbp />);
    await screen.findByRole('switch', { name: /Crear los pedidos en GBP/ });

    fireEvent.change(screen.getByLabelText(/Solo estos pedidos/), { target: { value: '2153740201, 2153740201' } });
    fireEvent.click(screen.getByRole('switch', { name: /Crear los pedidos en GBP/ }));
    expect(await screen.findByText('Encender el envío a GBP')).toBeInTheDocument();
    expect(envioGbpAPI.guardar).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Encender' }));

    await waitFor(() =>
      expect(envioGbpAPI.guardar).toHaveBeenCalledWith({ enabled: true, only_orders: [2153740201], send_from: null }),
    );
    expect(await screen.findByRole('switch', { name: /Crear los pedidos en GBP/ })).toHaveAttribute('aria-checked', 'true');
    expect(envioGbpAPI.cambios).toHaveBeenCalledTimes(2);
  });

  it('saving keeps the same "send from" moment in a non-UTC time zone', async () => {
    const zona = globalThis.process.env.TZ;
    globalThis.process.env.TZ = 'America/Argentina/Buenos_Aires';
    try {
      const encendido = { ...APAGADO, enabled: true, send_from: '2026-12-22T10:00:00.000Z' };
      envioGbpAPI.estado.mockResolvedValue({ data: { ...ESTADO, config: encendido } });
      envioGbpAPI.guardar.mockImplementation((datos) => Promise.resolve({ data: { ...encendido, ...datos } }));
      render(<EnvioGbp />);

      expect(await screen.findByLabelText(/Pedidos creados desde/)).toHaveValue('2026-12-22T07:00');
      fireEvent.click(screen.getByRole('button', { name: 'Guardar cambios' }));
      await waitFor(() => expect(envioGbpAPI.guardar).toHaveBeenCalledTimes(1));
      fireEvent.click(screen.getByRole('button', { name: 'Guardar cambios' }));
      await waitFor(() => expect(envioGbpAPI.guardar).toHaveBeenCalledTimes(2));

      expect(envioGbpAPI.guardar.mock.calls.map(([datos]) => datos.send_from)).toEqual([
        '2026-12-22T10:00:00.000Z',
        '2026-12-22T10:00:00.000Z',
      ]);
    } finally {
      globalThis.process.env.TZ = zona;
    }
  });

  it('without the permission the switch cannot be changed', async () => {
    envioGbpAPI.estado.mockResolvedValue({ data: { ...ESTADO, puede_cambiar: false } });
    render(<EnvioGbp />);

    expect(await screen.findByRole('switch', { name: /Crear los pedidos en GBP/ })).toBeDisabled();
    expect(screen.getByText(/tienda_nube.enviar_pedidos_gbp/)).toBeInTheDocument();
  });

  it('warns when the Tienda Nube channel has no GBP user', async () => {
    envioGbpAPI.estado.mockResolvedValue({ data: { ...ESTADO, canal_configurado: false } });
    render(<EnvioGbp />);

    expect(await screen.findByText(/no tiene usuario de GBP/)).toBeInTheDocument();
  });

  it('lists who changed the switch', async () => {
    envioGbpAPI.cambios.mockResolvedValue({
      data: [{ id: 1, usuario: 'Ana', cambiado_at: '2026-12-22T15:00:00Z', antes: APAGADO, despues: { ...APAGADO, enabled: true } }],
    });
    render(<EnvioGbp />);

    const historial = await screen.findByRole('table', { name: 'Cambios del envío' });
    expect(within(historial).getByText('Ana')).toBeInTheDocument();
    expect(within(historial).getByText('Encendido')).toBeInTheDocument();
  });

  it('shows the backlog comparison with the orders that differ unexplained', async () => {
    render(<EnvioGbp />);

    fireEvent.click(await screen.findByRole('button', { name: /Comparación del backlog/ }));
    const tabla = await screen.findByRole('table', { name: 'Pedidos con diferencias sin explicar' });
    expect(within(tabla).getByText('#3003')).toBeInTheDocument();
    expect(within(tabla).getByText('Vendedor')).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Comparación por período' })).toBeInTheDocument();
  });
});
