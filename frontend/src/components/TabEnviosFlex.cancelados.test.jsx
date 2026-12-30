/**
 * Envíos Flex: a cancelled Flex sale that was not delivered costs $0, unless they went to the buyer's home. The tick
 * comes set from ML's visit and a person can change it (owner, 30/12). Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import api from '../services/api';
import TabEnviosFlex from './TabEnviosFlex';

const permisos = vi.hoisted(() => ({ config: true }));
vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../services/zebraPrint', () => ({ printZpl: vi.fn() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => codigo !== 'envios_flex.config' || permisos.config }),
}));
vi.mock('../contexts/SSEContext', () => ({ useSSE: () => ({ isDegraded: () => false, subscribe: () => () => {} }) }));
vi.mock('../hooks/useSSEChannel', () => ({ useSSEChannel: () => {} }));
vi.mock('./MapaEnviosFlex', () => ({ default: () => null }));
vi.mock('./CalendarioEnvios', () => ({ default: () => null }));
vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count }) => ({
    getVirtualItems: () => Array.from({ length: count }, (_, index) => ({ index, key: index, start: 0, end: 0, size: 40 })),
    getTotalSize: () => 0,
    measureElement: () => {},
    scrollToIndex: () => {},
  }),
}));

const TILDE = /Fueron hasta la casa del cliente: la logística lo cobra igual/;
const base = { mlstatus: 'cancelled', fecha_envio: '2026-12-29', es_manual: false, costo_override: null };
const cancelado = { ...base, flex_cancelado: true, costo_si_se_cobra: 4280 };
const VISITADO = {
  ...cancelado, shipping_id: '47000000001', mlreceiver_name: 'Persona Uno',
  visita_cobrada: true, visita_ml_at: '2026-12-28T15:20:00.000-03:00', costo_envio: 4280,
};
const SIN_VISITA = {
  ...cancelado, shipping_id: '47000000002', mlreceiver_name: 'Persona Dos', visita_cobrada: false, costo_envio: 0,
};
const VIVO = {
  ...base, shipping_id: '47000000003', mlreceiver_name: 'Persona Tres', mlstatus: 'shipped', costo_envio: 5000,
};

beforeEach(() => {
  vi.clearAllMocks();
  permisos.config = true;
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  api.get.mockImplementation(async (url) =>
    url.startsWith('/etiquetas-envio?') ? { data: [VISITADO, SIN_VISITA, VIVO] } : { data: [] });
  api.put.mockImplementation(async () => ({ data: { ok: true } }));
});
afterEach(() => vi.unstubAllGlobals());

const abrir = () => render(<TabEnviosFlex operador={{ operadorActivo: { id: 7 } }} />);
const fila = async (envio) => (await screen.findByText(envio.mlreceiver_name)).closest('tr');
const tilde = async (envio) => within(await fila(envio)).getByRole('checkbox', { name: TILDE });

describe('Envíos Flex: cancelled and not delivered', () => {
  it('comes ticked when ML says they went, costs $0 when not, and a live one has no tick', async () => {
    abrir();
    expect(await tilde(VISITADO)).toBeChecked();
    expect(await tilde(SIN_VISITA)).not.toBeChecked();
    expect(within(await fila(SIN_VISITA)).getByText('$0')).toBeInTheDocument();
    expect(within(await fila(VIVO)).queryByRole('checkbox', { name: TILDE })).toBeNull();
  });

  it('ticking counts the cost in the row and in the total, and says who did it', async () => {
    api.put.mockResolvedValue({ data: { ok: true, visita_cobrada_at: '2026-12-30T10:00:00-03:00', visita_cobrada_usuario_nombre: 'Persona Admin' } });
    abrir();
    fireEvent.click(await tilde(SIN_VISITA));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith(
      `/etiquetas-envio/${SIN_VISITA.shipping_id}/visita-cobrada`, { visita_cobrada: true, operador_id: 7 },
    ));
    await waitFor(async () => expect(within(await fila(SIN_VISITA)).getByText('$4.280')).toBeInTheDocument());
    expect(await tilde(SIN_VISITA)).toBeChecked();
    expect(screen.getByText('$13.560')).toBeInTheDocument();
    expect((await tilde(SIN_VISITA)).closest('label')).toHaveAttribute('title', expect.stringMatching(/^Lo decidió Persona Admin el 30\/12/));
  });

  it('leaves the row as it was when the server refuses', async () => {
    api.put.mockRejectedValue({ response: { status: 409, data: { detail: 'No se puede' } } });
    abrir();
    fireEvent.click(await tilde(VISITADO));
    await waitFor(() => expect(api.put).toHaveBeenCalled());
    await waitFor(async () => expect(await tilde(VISITADO)).toBeEnabled());
    expect(await tilde(VISITADO)).toBeChecked();
    expect(within(await fila(VISITADO)).getByText('$4.280')).toBeInTheDocument();
  });

  it('the $0 of one nobody charges is not a cost to edit, and the tick does not open the editor', async () => {
    abrir();
    fireEvent.click(within(await fila(SIN_VISITA)).getByText('$0'));
    fireEvent.click(await tilde(VISITADO));
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1));
    expect(screen.queryByPlaceholderText('Vacío = auto')).toBeNull();
  });

  it('a cost edited by hand is the one that comes back when it is unticked and ticked again', async () => {
    abrir();
    fireEvent.click(within(await fila(VISITADO)).getByText('$4.280'));
    const costo = await screen.findByPlaceholderText('Vacío = auto');
    fireEvent.change(costo, { target: { value: '6000' } });
    fireEvent.keyDown(costo, { key: 'Enter' });
    await waitFor(async () => expect(within(await fila(VISITADO)).getByText('$6.000')).toBeInTheDocument());
    for (const total of ['$0', '$6.000']) {
      await waitFor(async () => expect(await tilde(VISITADO)).toBeEnabled());
      fireEvent.click(await tilde(VISITADO));
      await waitFor(async () => expect(within(await fila(VISITADO)).getByText(total)).toBeInTheDocument());
    }
  });

  it('on the phone the $0 opens the row, as any cell with nothing to edit', async () => {
    abrir();
    const celda = async (envio) => (await tilde(envio)).closest('td');
    expect(await celda(SIN_VISITA)).not.toHaveAttribute('data-tap');
    expect(await celda(VISITADO)).toHaveAttribute('data-tap');
  });

  it('says where the answer comes from', async () => {
    api.get.mockImplementation(async (url) => (url.startsWith('/etiquetas-envio?') ? {
      data: [VISITADO, { ...SIN_VISITA, visita_cobrada_at: '2026-12-29T12:05:00-03:00', visita_cobrada_usuario_nombre: 'Persona Admin' }],
    } : { data: [] }));
    abrir();
    expect((await tilde(VISITADO)).closest('label')).toHaveAttribute('title', expect.stringMatching(/^Según MercadoLibre, fueron el 28\/12/));
    expect((await tilde(SIN_VISITA)).closest('label')).toHaveAttribute('title', expect.stringMatching(/^Lo decidió Persona Admin el 29\/12/));
  });

  it('is not there for who cannot see costs', async () => {
    permisos.config = false;
    abrir();
    await fila(VISITADO);
    expect(screen.queryByRole('checkbox', { name: TILDE })).toBeNull();
  });
});
