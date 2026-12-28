/**
 * Preparación orders tab: per-order checks from /pedidos-local (odd/tasks/pedidos-doblados.md S4, S5).
 * - en_edicion: the order is being edited in GBP -> "En edición" badge.
 * - lineas_superan_total: Σ live lines above the order total -> "Revisar cantidades" badge.
 * A clean order shows neither, and keeps its items badge as before. Invented data.
 */

import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import TabPedidosExport from './TabPedidosExport';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => true }),
}));

const pedido = (soh_id, extra) => ({
  soh_id,
  comp_id: 1,
  bra_id: 7,
  nombre_cliente: `Cliente ${soh_id}`,
  soh_cd: '2026-11-30T15:18:39',
  total_items: 5,
  items: [{ item_id: 11, cantidad: 5, item_desc: 'Router', item_code: 'SKU11' }],
  ...extra,
});

function mockPedidos(pedidos) {
  api.get.mockImplementation((url) => {
    if (url.startsWith('/pedidos-local?')) return Promise.resolve({ data: pedidos });
    if (url === '/pedidos-local/estadisticas') return Promise.resolve({ data: { total_pedidos: pedidos.length } });
    return Promise.resolve({ data: [] });
  });
  api.post.mockResolvedValue({ data: {} });
}

async function rowOf(sohId) {
  const cell = await screen.findByText(`GBP: ${sohId}`);
  return cell.closest('tr');
}

describe('TabPedidosExport - order checks', () => {
  it('shows "En edición" with its tooltip on an order being edited in GBP', async () => {
    mockPedidos([pedido(880004, { en_edicion: true, lineas_superan_total: false })]);

    render(<TabPedidosExport />);

    const badge = within(await rowOf(880004)).getByText('En edición');
    expect(badge.closest('[title]')).toHaveAttribute(
      'title',
      'El pedido se está editando en GBP; las cantidades pueden estar duplicadas hasta que se guarde.',
    );
    expect(screen.queryByText('Revisar cantidades')).not.toBeInTheDocument();
  });

  it('shows "Revisar cantidades" with its tooltip when the lines exceed the order total', async () => {
    mockPedidos([pedido(880003, { en_edicion: false, lineas_superan_total: true })]);

    render(<TabPedidosExport />);

    const badge = within(await rowOf(880003)).getByText('Revisar cantidades');
    expect(badge.closest('[title]')).toHaveAttribute('title', 'La suma de las líneas supera el total del pedido en GBP.');
    expect(screen.queryByText('En edición')).not.toBeInTheDocument();
  });

  it('keeps a clean order as before: no check badge, same items badge', async () => {
    mockPedidos([pedido(880002, { en_edicion: false, lineas_superan_total: false })]);

    render(<TabPedidosExport />);

    const row = await rowOf(880002);
    expect(within(row).getByText('5 items')).toBeInTheDocument();
    expect(within(row).queryByText('En edición')).not.toBeInTheDocument();
    expect(within(row).queryByText('Revisar cantidades')).not.toBeInTheDocument();
  });

  it('treats an answer without the check fields as a clean order', async () => {
    mockPedidos([pedido(880010)]);

    render(<TabPedidosExport />);

    const row = await rowOf(880010);
    expect(within(row).queryByText('En edición')).not.toBeInTheDocument();
    expect(within(row).queryByText('Revisar cantidades')).not.toBeInTheDocument();
  });
});

describe('TabPedidosExport - sync button', () => {
  async function sincronizar() {
    mockPedidos([]);
    render(<TabPedidosExport />);
    fireEvent.click(await screen.findByRole('button', { name: 'Sync ERP' }));
    const confirmar = await screen.findAllByRole('button', { name: /Confirmar|Aceptar/ });
    return () => fireEvent.click(confirmar[confirmar.length - 1]);
  }

  it('says it is already running, not that it failed, when another sync has the turn', async () => {
    const mensaje = 'Ya se están sincronizando los pedidos. Probá de nuevo en un minuto.';
    const confirmar = await sincronizar();
    api.post.mockRejectedValue({ response: { status: 409, data: { detail: mensaje } } });
    confirmar();

    expect(await screen.findByText(mensaje)).toBeInTheDocument();
  });

  it('says what the server answered when it went well', async () => {
    const confirmar = await sincronizar();
    api.post.mockResolvedValue({ data: { mensaje: 'Sincronización completada exitosamente' } });
    confirmar();

    expect(await screen.findByText('Sincronización completada exitosamente')).toBeInTheDocument();
  });
});
