import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import ModalPedidoDetalle from './ModalPedidoDetalle';

// NOTE: vite.config.js sets `css: false` for the test run, so CSS Module class
// names do NOT resolve. Never assert on className — assert on text, roles, testids.

const permisoState = vi.hoisted(() => ({ gestionar: true, controlada: true }));

vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({
    permisos: [],
    rol: null,
    tienePermiso: (key) => {
      if (key === 'administracion.gestionar_ordenes_compra') return permisoState.gestionar;
      if (key === 'administracion.actualizar_oc_controlada') return permisoState.controlada;
      return true;
    },
    cargandoPermisos: false,
  }),
  PermisosProvider: ({ children }) => children,
}));

const FACTURA_ROW = {
  id: 10,
  pedido_id: 1,
  numero: 'FA-10',
  created_at: '2026-09-23T12:00:00Z',
  created_by_id: 1,
  cargada: false,
  cargada_marked_at: null,
  cargada_marked_by_id: null,
};

const PEDIDO_BASE = {
  id: 1,
  numero: 'P-01-2026-00001',
  estado: 'aprobado',
  tipo: 'mercaderia',
  empresa_id: 1,
  empresa_nombre: 'Empresa Uno',
  proveedor_id: 2,
  proveedor_nombre: 'Proveedor Uno',
  moneda: 'ARS',
  monto: '1000.00',
  oc_vinculada: false,
  oc_poh_id: null,
  oc_match_status: null,
  factura_cargada: false,
  tiene_numero_factura: true,
  factura_documentos: [FACTURA_ROW],
  facturas_documento: 'FA-10; FA-99-BLOB',
  pedidos_documento: 'NV-1',
  numero_factura: null,
  imputaciones: [],
  eventos: [],
};

function mockPedido(pedido, ocDetalle = null) {
  api.get.mockImplementation((url) => {
    if (url === `/administracion/compras/pedidos/${pedido.id}`) {
      return Promise.resolve({ data: pedido });
    }
    if (url === `/administracion/compras/pedidos/${pedido.id}/orden-compra/detalle`) {
      return Promise.resolve({
        data:
          ocDetalle ?? {
            oc_comp_id: pedido.oc_comp_id ?? 1,
            oc_bra_id: pedido.oc_bra_id ?? 1,
            oc_poh_id: pedido.oc_poh_id,
            lines: [],
          },
      });
    }
    return Promise.resolve({ data: [] });
  });
}

async function renderDetalleWithOc(pedido, ocDetalle) {
  mockPedido(pedido, ocDetalle);
  render(<ModalPedidoDetalle pedidoId={pedido.id} onClose={() => {}} />);
  await screen.findByText(`Pedido ${pedido.numero}`);
}

async function renderDetalle(pedido) {
  mockPedido(pedido);
  render(<ModalPedidoDetalle pedidoId={pedido.id} onClose={() => {}} />);
  await screen.findByText(`Pedido ${pedido.numero}`);
}

beforeEach(() => {
  permisoState.gestionar = true;
  permisoState.controlada = true;
});

describe('ModalPedidoDetalle — constancia vs cargada ERP', () => {
  it('chip-off-with-numbers: shows constancia + unchecked ERP box; blob is not cargada', async () => {
    await renderDetalle(PEDIDO_BASE);

    expect(screen.getByText('FA-10')).toBeInTheDocument();
    const checkbox = screen.getByRole('checkbox', { name: 'Cargada en ERP FA-10' });
    expect(checkbox).not.toBeChecked();
    expect(screen.queryByTestId('chip-factura-cargada')).not.toBeInTheDocument();
    expect(screen.getByTestId('chip-numero-factura')).toHaveTextContent('Número');
    expect(screen.queryByText('FA-99-BLOB')).not.toBeInTheDocument();
    expect(screen.getByText('NV-1')).toBeInTheDocument();
    expect(
      screen.queryByRole('checkbox', { name: /NV-1|Pedido/i })
    ).not.toBeInTheDocument();
  });

  it('does not treat leftover facturas_documento text as cargada or as a checkbox', async () => {
    await renderDetalle({
      ...PEDIDO_BASE,
      tiene_numero_factura: false,
      factura_documentos: [],
      facturas_documento: 'FA-BLOB-ONLY',
    });

    expect(screen.getByText('FA-BLOB-ONLY')).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: /Cargada en ERP/ })).not.toBeInTheDocument();
    expect(screen.queryByTestId('chip-factura-cargada')).not.toBeInTheDocument();
    expect(screen.queryByTestId('chip-numero-factura')).not.toBeInTheDocument();
  });

  it('chip-on-after-check: PATCH {cargada:true} lights the Factura chip', async () => {
    const user = userEvent.setup();
    api.patch.mockResolvedValue({
      data: {
        ...FACTURA_ROW,
        cargada: true,
        cargada_marked_at: '2026-09-23T12:05:00Z',
        cargada_marked_by_id: 1,
      },
    });
    await renderDetalle(PEDIDO_BASE);

    await user.click(screen.getByRole('checkbox', { name: 'Cargada en ERP FA-10' }));

    await waitFor(() => {
      expect(api.patch).toHaveBeenCalledWith(
        '/administracion/compras/pedidos/1/factura-documentos/10',
        { cargada: true }
      );
    });
    await waitFor(() => {
      expect(screen.getByRole('checkbox', { name: 'Cargada en ERP FA-10' })).toBeChecked();
      expect(screen.getByTestId('chip-factura-cargada')).toHaveTextContent('Factura');
    });
    expect(screen.queryByTestId('chip-numero-factura')).not.toBeInTheDocument();
  });

  it('checkbox follows persisted cargada on first render', async () => {
    await renderDetalle({
      ...PEDIDO_BASE,
      factura_cargada: true,
      factura_documentos: [{ ...FACTURA_ROW, cargada: true }],
    });

    expect(screen.getByRole('checkbox', { name: 'Cargada en ERP FA-10' })).toBeChecked();
    expect(screen.getByTestId('chip-factura-cargada')).toHaveTextContent('Factura');
  });
});

describe('ModalPedidoDetalle — resolver faltantes', () => {
  it('shows required textarea and POSTs {texto} when eje is faltantes_sin_res', async () => {
    const user = userEvent.setup();
    api.post.mockResolvedValue({
      data: { pedido_id: 1, faltantes_resuelto_en: '2026-09-23T15:00:00Z' },
    });
    await renderDetalle({
      ...PEDIDO_BASE,
      estado: 'con_faltantes',
      eje_procesal: 'faltantes_sin_res',
    });

    expect(screen.getByText('Faltantes')).toBeInTheDocument();
    const textarea = screen.getByLabelText(/resoluci[oó]n de faltantes/i);
    expect(textarea).toBeRequired();
    expect(screen.getByRole('button', { name: 'Resolver faltantes' })).toBeDisabled();

    await user.type(textarea, 'Comprar 2 cajas y entregar en dock');
    await user.click(screen.getByRole('button', { name: 'Resolver faltantes' }));

    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        '/administracion/compras/pedidos/1/faltantes/resolver',
        { texto: 'Comprar 2 cajas y entregar en dock' }
      );
    });
    await waitFor(() => {
      expect(screen.getByText('Faltantes con resolución')).toBeInTheDocument();
    });
    expect(screen.queryByLabelText(/resoluci[oó]n de faltantes/i)).not.toBeInTheDocument();
  });

  it('hides the resolver form after stamp and labels faltantes_con_res', async () => {
    await renderDetalle({
      ...PEDIDO_BASE,
      estado: 'con_faltantes',
      eje_procesal: 'faltantes_con_res',
      faltantes_resuelto_en: '2026-09-23T15:00:00Z',
    });

    expect(screen.getByText('Faltantes con resolución')).toBeInTheDocument();
    expect(screen.queryByLabelText(/resoluci[oó]n de faltantes/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Resolver faltantes' })).not.toBeInTheDocument();
  });
});

describe('ModalPedidoDetalle — Vincular OC stays available', () => {
  it('shows Vincular OC when mercadería already has oc_poh_id', async () => {
    await renderDetalle({
      ...PEDIDO_BASE,
      oc_poh_id: 100,
      oc_comp_id: 1,
      oc_bra_id: 1,
    });

    expect(screen.getByRole('button', { name: /^\s*Vincular OC\s*$/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Desvincular OC/ })).toBeInTheDocument();
    expect(screen.getByText('#100')).toBeInTheDocument();
  });

  it('lists every linked OC from ocs[], not only the header oc_poh_id', async () => {
    await renderDetalle({
      ...PEDIDO_BASE,
      oc_poh_id: 100,
      oc_comp_id: 1,
      oc_bra_id: 1,
      ocs: [
        { oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 100 },
        { oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 200 },
      ],
    });

    expect(screen.getByText('#100')).toBeInTheDocument();
    expect(screen.getByText('#200')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^\s*Vincular OC\s*$/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Desvincular OC/ })).toBeInTheDocument();
  });

  it('hides Vincular OC for tipo=servicio even with gestionar permiso', async () => {
    await renderDetalle({
      ...PEDIDO_BASE,
      tipo: 'servicio',
      oc_poh_id: null,
    });

    expect(screen.queryByRole('button', { name: /^\s*Vincular OC\s*$/ })).not.toBeInTheDocument();
  });

  it('hides Vincular OC when gestionar_ordenes_compra is missing', async () => {
    permisoState.gestionar = false;
    await renderDetalle({
      ...PEDIDO_BASE,
      oc_poh_id: 100,
      oc_comp_id: 1,
      oc_bra_id: 1,
    });

    expect(screen.queryByRole('button', { name: /^\s*Vincular OC\s*$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Desvincular OC/ })).not.toBeInTheDocument();
  });

  it('shows Vincular OC for mercadería with no OC', async () => {
    await renderDetalle({
      ...PEDIDO_BASE,
      oc_poh_id: null,
    });

    expect(screen.getByRole('button', { name: /^\s*Vincular OC\s*$/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Desvincular OC/ })).not.toBeInTheDocument();
  });
});

describe('ModalPedidoDetalle — OC breakdown table', () => {
  it('shows código and descripción, not Item ID or Depósito headers', async () => {
    await renderDetalleWithOc(
      {
        ...PEDIDO_BASE,
        oc_poh_id: 100,
        oc_comp_id: 1,
        oc_bra_id: 1,
      },
      {
        oc_comp_id: 1,
        oc_bra_id: 1,
        oc_poh_id: 100,
        lines: [
          {
            pod_id: 1,
            item_id: 55,
            item_code: 'SKU-55',
            item_nombre: 'Memoria RAM 16GB',
            oc_poh_id: 100,
            oc_comp_id: 1,
            oc_bra_id: 1,
            pod_qty: '10',
            saldo_pendiente: '2',
          },
        ],
      },
    );

    expect(await screen.findByText('Memoria RAM 16GB')).toBeInTheDocument();
    expect(screen.getByText('#SKU-55')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Código' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Descripción' })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Item ID' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Depósito' })).not.toBeInTheDocument();
  });

  it('stacks one table per linked OC', async () => {
    await renderDetalleWithOc(
      {
        ...PEDIDO_BASE,
        oc_poh_id: 100,
        oc_comp_id: 1,
        oc_bra_id: 1,
        ocs: [
          { oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 100 },
          { oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 200 },
        ],
      },
      {
        oc_comp_id: 1,
        oc_bra_id: 1,
        oc_poh_id: 100,
        lines: [
          {
            pod_id: 1,
            item_code: 'A-1',
            item_nombre: 'Linea OC 100',
            oc_poh_id: 100,
            oc_comp_id: 1,
            oc_bra_id: 1,
            pod_qty: '1',
            saldo_pendiente: '0',
          },
          {
            pod_id: 2,
            item_code: 'B-2',
            item_nombre: 'Linea OC 200',
            oc_poh_id: 200,
            oc_comp_id: 1,
            oc_bra_id: 1,
            pod_qty: '3',
            saldo_pendiente: '1',
          },
        ],
      },
    );

    expect(await screen.findByRole('heading', { name: 'OC #100' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'OC #200' })).toBeInTheDocument();
    expect(screen.getByText('Linea OC 100')).toBeInTheDocument();
    expect(screen.getByText('Linea OC 200')).toBeInTheDocument();
  });
});

describe('ModalPedidoDetalle — Actualizar OC banner', () => {
  const PEDIDO_OC = {
    ...PEDIDO_BASE,
    estado: 'pagado',
    oc_vinculada: true,
    oc_poh_id: 100,
    oc_comp_id: 1,
    oc_bra_id: 1,
    ocs: [
      { oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 100 },
      { oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 200 },
    ],
  };

  const syncRow = (pohId, overrides = {}) => ({
    oc_comp_id: 1,
    oc_bra_id: 1,
    oc_poh_id: pohId,
    header: { created: 0, updated: 1, error: 0 },
    detail: { created: 0, updated: 3, deleted: 0, error: 0 },
    detail_lines: 3,
    deleted_pod_ids: [],
    deleted_pod_ids_with_local_activity: [],
    prune_skipped: false,
    ...overrides,
  });

  async function clickSync(synced) {
    api.post.mockResolvedValueOnce({ data: { synced } });
    await renderDetalleWithOc(PEDIDO_OC);
    await userEvent.click(await screen.findByRole('button', { name: /Actualizar OC/ }));
  }

  it('counts only created + deleted lines, not updated rows', async () => {
    await clickSync([
      syncRow(100, { detail: { created: 1, updated: 5, deleted: 1, error: 0 } }),
      syncRow(200),
    ]);
    expect(await screen.findByRole('status')).toHaveTextContent(
      'OC actualizada desde el ERP (2 líneas agregadas o quitadas).',
    );
  });

  it('warns for the OC whose prune was skipped even when another OC synced fine', async () => {
    await clickSync([syncRow(100), syncRow(200, { prune_skipped: true, detail_lines: 2 })]);
    expect(
      await screen.findByText(/OC #200: el ERP no devolvió líneas válidas; no se quitaron líneas del detalle\./),
    ).toBeInTheDocument();
    expect(screen.queryByText(/OC #100: el ERP/)).not.toBeInTheDocument();
    // The change summary still shows next to the warning, never replaced by it.
    expect(screen.getByRole('status')).toHaveTextContent('OC actualizada desde el ERP');
  });

  it('warns with the pruned pod_ids that had local arribos/ingresos', async () => {
    await clickSync([
      syncRow(100, {
        detail: { created: 0, updated: 1, deleted: 2, error: 0 },
        deleted_pod_ids: [10, 11],
        deleted_pod_ids_with_local_activity: [10, 11],
      }),
    ]);
    expect(
      await screen.findByText(/OC #100: se quitaron líneas borradas en GBP que tenían arribos cargados sin ingresos \(pod_id: 10, 11\)/),
    ).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('OC actualizada desde el ERP');
  });

  it('shows the change summary in addition to the warnings', async () => {
    await clickSync([
      syncRow(100, {
        prune_skipped: true,
        cambios: [{ accion: 'agregada', pod_id: 5, item_id: 50, antes: {}, despues: { pod_qty: '7' } }],
      }),
    ]);
    expect(await screen.findByText(/OC #100: el ERP no devolvió líneas válidas/)).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('OC #100: 1 línea agregada.');
  });

  it('summarizes what the refresh changed per OC', async () => {
    await clickSync([
      syncRow(100, {
        cambios: [
          { accion: 'quitada', pod_id: 1, item_id: 10, antes: { pod_qty: '3' }, despues: {} },
          { accion: 'quitada_con_recepcion', pod_id: 2, item_id: 20, antes: { pod_qty: '6' }, despues: { pod_qty: '0' } },
          { accion: 'cantidad_bajada', pod_id: 3, item_id: 30, antes: { pod_qty: '10' }, despues: { pod_qty: '6' } },
          { accion: 'cantidad_bajada', pod_id: 4, item_id: 40, antes: { pod_qty: '9' }, despues: { pod_qty: '5' } },
          { accion: 'cantidad_subida', pod_id: 6, item_id: 60, antes: { pod_qty: '2' }, despues: { pod_qty: '4' } },
          { accion: 'sobrante', pod_id: 2, item_id: 20, antes: { sobrante: '0' }, despues: { sobrante: '2' } },
          { accion: 'agregada', pod_id: 5, item_id: 50, antes: {}, despues: { pod_qty: '7' } },
        ],
      }),
      syncRow(200, { cambios: [] }),
    ]);
    expect(await screen.findByRole('status')).toHaveTextContent(
      'OC #100: 1 línea quitada, 1 línea borrada en GBP con recepción (queda en 0), 2 cantidades bajadas, 1 cantidad subida, 1 sobrante marcado, 1 línea agregada. OC #200: sin cambios.',
    );
  });

  it('reports a refresh that changed nothing', async () => {
    await clickSync([syncRow(100, { cambios: [] })]);
    expect(await screen.findByRole('status')).toHaveTextContent('OC #100: sin cambios.');
  });

  it.each(['controlado', 'con_faltantes'])(
    'refreshes a %s pedido with the "Actualizar OC controlada" permission',
    async (estado) => {
      api.post.mockResolvedValueOnce({ data: { synced: [syncRow(100, { cambios: [] })] } });
      await renderDetalleWithOc({ ...PEDIDO_OC, estado });
      const button = await screen.findByRole('button', { name: /Actualizar OC/ });
      expect(button).toBeEnabled();
      await userEvent.click(button);
      expect(await screen.findByRole('status')).toHaveTextContent('OC #100: sin cambios.');
    },
  );

  it.each(['controlado', 'con_faltantes'])(
    'keeps Actualizar OC blocked on a %s pedido without that permission',
    async (estado) => {
      permisoState.controlada = false;
      await renderDetalleWithOc({ ...PEDIDO_OC, estado });
      const button = await screen.findByRole('button', { name: /Actualizar OC/ });
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute('title', expect.stringMatching(/permiso "Actualizar OC controlada"/));
    },
  );

  it('refreshes a pedido not yet controlled without that permission', async () => {
    permisoState.controlada = false;
    await renderDetalleWithOc(PEDIDO_OC);
    expect(await screen.findByRole('button', { name: /Actualizar OC/ })).toBeEnabled();
  });

  it('shows success for an older response without the new fields', async () => {
    const legacy = {
      oc_comp_id: 1,
      oc_bra_id: 1,
      oc_poh_id: 100,
      header: { created: 0, updated: 1, error: 0 },
      detail: { created: 0, updated: 3, deleted: 0, error: 0 },
      detail_lines: 3,
    };
    await clickSync([legacy]);
    expect(await screen.findByRole('status')).toHaveTextContent(
      'OC actualizada desde el ERP (sin altas ni bajas de líneas',
    );
  });
});

describe('ModalPedidoDetalle — sobrantes of the OC lines', () => {
  const PEDIDO_OC = {
    ...PEDIDO_BASE,
    estado: 'controlado',
    oc_vinculada: true,
    oc_poh_id: 100,
    oc_comp_id: 1,
    oc_bra_id: 1,
    ocs: [{ oc_comp_id: 1, oc_bra_id: 1, oc_poh_id: 100 }],
  };
  const DETALLE = {
    oc_comp_id: 1,
    oc_bra_id: 1,
    oc_poh_id: 100,
    lines: [
      { pod_id: 1, item_code: 'A1', item_nombre: 'Memoria', pod_qty: '2', saldo_pendiente: '0', sobrante: '3', sobrante_id: 77, oc_poh_id: 100 },
      { pod_id: 2, item_code: 'B2', item_nombre: 'Disco', pod_qty: '5', saldo_pendiente: '5', sobrante: '0', sobrante_id: null, oc_poh_id: 100 },
    ],
  };

  it('shows the sobrante of each line', async () => {
    await renderDetalleWithOc(PEDIDO_OC, DETALLE);
    expect(await screen.findByRole('columnheader', { name: 'Sobrante' })).toBeInTheDocument();
    const fila = screen.getByText('Memoria').closest('tr');
    expect(fila).toHaveTextContent('3');
  });

  it('lets only holders of the permission correct or remove a sobrante', async () => {
    permisoState.controlada = false;
    await renderDetalleWithOc(PEDIDO_OC, DETALLE);
    await screen.findByText('Memoria');
    expect(screen.queryByRole('button', { name: /Corregir sobrante/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Quitar sobrante/ })).not.toBeInTheDocument();
  });

  it('corrects a sobrante and reloads the OC', async () => {
    api.patch.mockResolvedValueOnce({ data: { id: 77, cantidad: '1' } });
    await renderDetalleWithOc(PEDIDO_OC, DETALLE);
    await userEvent.click(await screen.findByRole('button', { name: 'Corregir sobrante de Memoria' }));
    const input = screen.getByRole('spinbutton', { name: 'Sobrante de Memoria' });
    await userEvent.clear(input);
    await userEvent.type(input, '1');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar sobrante' }));
    await waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/administracion/compras/pedidos/1/sobrantes/77', { cantidad: 1 }),
    );
  });

  it('does not let a fractional sobrante be saved', async () => {
    await renderDetalleWithOc(PEDIDO_OC, DETALLE);
    await userEvent.click(await screen.findByRole('button', { name: 'Corregir sobrante de Memoria' }));
    const input = screen.getByRole('spinbutton', { name: 'Sobrante de Memoria' });
    await userEvent.clear(input);
    await userEvent.type(input, '1.5');
    expect(screen.getByRole('button', { name: 'Guardar sobrante' })).toBeDisabled();
  });

  it('keeps the modal up with a readable message when the backend rejects the sobrante', async () => {
    api.patch.mockRejectedValueOnce({
      response: { status: 422, data: { detail: [{ loc: ['body', 'cantidad'], msg: 'Value error' }] } },
    });
    await renderDetalleWithOc(PEDIDO_OC, DETALLE);
    await userEvent.click(await screen.findByRole('button', { name: 'Corregir sobrante de Memoria' }));
    const input = screen.getByRole('spinbutton', { name: 'Sobrante de Memoria' });
    await userEvent.clear(input);
    await userEvent.type(input, '2');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar sobrante' }));
    expect(await screen.findByText('No se pudo corregir el sobrante.')).toBeInTheDocument();
    expect(screen.getByText(`Pedido ${PEDIDO_OC.numero}`)).toBeInTheDocument();
  });

  it('removes a sobrante', async () => {
    api.delete.mockResolvedValueOnce({ data: null });
    await renderDetalleWithOc(PEDIDO_OC, DETALLE);
    await userEvent.click(await screen.findByRole('button', { name: 'Quitar sobrante de Memoria' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith('/administracion/compras/pedidos/1/sobrantes/77'));
  });
});

describe('ModalPedidoDetalle — sell in a revisar', () => {
  const COBRADO = {
    kind: 'purchase', id: 3, description: 'Sell in de la factura', mode: 'monto_total', value: '900.00', amount: '900.00',
    currency: 'ARS', tactical_name: 'Tactical cobrado', review_reason: 'collected',
  };

  it.each([['cancelado', true], ['aprobado', false]])('order %s shows it: %s', async (estado, visible) => {
    mockPedido({ ...PEDIDO_BASE, estado, sell_ins: [COBRADO] });
    render(<ModalPedidoDetalle pedidoId={1} onClose={() => {}} />);
    await screen.findByText('Proveedor Uno');
    expect(Boolean(screen.queryByText('Sell in a revisar'))).toBe(visible);
  });

  it('a draft that was never sent back shows nothing', async () => {
    mockPedido({ ...PEDIDO_BASE, estado: 'borrador', sell_ins: [{ ...COBRADO, review_reason: 'other_orders', check: null }] });
    render(<ModalPedidoDetalle pedidoId={1} onClose={() => {}} />);
    await screen.findByText('Proveedor Uno');
    expect(screen.queryByText(/Tactical cobrado/)).not.toBeInTheDocument();
  });

  it('an order being corrected says what approving it does; once approved, only what is left to review', async () => {
    const pausado = { ...COBRADO, id: 4, tactical_name: 'Tactical octubre', review_reason: null, check: 'applies' };
    const cambiado = { ...COBRADO, check: 'review', check_reason: 'la corrección cambia lo que ya se cobró' };
    mockPedido({ ...PEDIDO_BASE, estado: 'borrador', sell_ins: [pausado, cambiado] });
    const { unmount } = render(<ModalPedidoDetalle pedidoId={1} onClose={() => {}} />);
    expect(await screen.findByText('Aplica, con el monto recalculado')).toBeInTheDocument();
    expect(screen.getByText('No se toca, queda a revisar').closest('section')).toHaveTextContent('cambia lo que ya se cobró');
    unmount();

    mockPedido({ ...PEDIDO_BASE, estado: 'aprobado', sell_ins: [{ ...pausado, check: null }, cambiado] });
    render(<ModalPedidoDetalle pedidoId={1} onClose={() => {}} />);
    expect((await screen.findByText('Sell in a revisar')).closest('section')).toHaveTextContent('Tactical cobrado');
    expect(screen.queryByText(/Tactical octubre/)).not.toBeInTheDocument();
  });
});
