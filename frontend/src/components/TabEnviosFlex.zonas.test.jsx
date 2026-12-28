/**
 * Envíos Flex: a mass assignment leaves out the shipments of zones that logistics does not do, says how many and which,
 * and keeps them ticked to choose another one (owner, 28/12). Invented data.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import api from '../services/api';
import TabEnviosFlex from './TabEnviosFlex';

vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../services/zebraPrint', () => ({ printZpl: vi.fn() }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => true }),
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

const envio = (n) => ({
  shipping_id: `4700000000${n}`,
  mlreceiver_name: `Persona Demo ${n}`,
  mlstatus: 'ready_to_ship',
  fecha_envio: '2026-12-29',
  es_manual: false,
});
const UNO = envio(1).shipping_id;
const DOS = envio(2).shipping_id;
let respuesta;
let conflictos;

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  conflictos = { sobrescribiria: 0 };
  respuesta = { ok: true, actualizadas: 1, salteadas: 0, fuera_de_zona: [{ shipping_id: UNO, zona: 'Cañuelas (CP 1814)' }] };
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/etiquetas-envio?')) return { data: [envio(1), envio(2)] };
    if (url.startsWith('/logisticas')) return { data: [{ id: 3, nombre: 'Elite Demo', activa: true }] };
    return { data: [] };
  });
  api.post.mockImplementation(async () => ({ data: conflictos }));
  api.put.mockImplementation(async () => ({ data: respuesta }));
});
afterEach(() => vi.unstubAllGlobals());

async function asignarLasDos() {
  render(<TabEnviosFlex />);
  fireEvent.click(await screen.findByLabelText(`Seleccionar envío ${UNO}`));
  fireEvent.click(screen.getByLabelText(`Seleccionar envío ${DOS}`));
  const selector = screen.getAllByRole('combobox').filter((s) => within(s).queryByRole('option', { name: 'Elite Demo' })).at(-1);
  fireEvent.change(selector, { target: { value: '3' } });
  fireEvent.click(within(selector.parentElement).getByRole('button', { name: 'Asignar' }));
}

describe('Envíos Flex: zones a logistics does not do', () => {
  it('says how many and which were left out, and leaves only those ticked', async () => {
    await asignarLasDos();
    const aviso = await screen.findByRole('region', { name: 'Zonas que Elite Demo no hace' });
    expect(within(aviso).getByRole('status')).toHaveTextContent('1 envío de zonas que Elite Demo no hace.');
    fireEvent.click(within(aviso).getByRole('button', { name: 'Ver cuáles' }));
    expect(within(aviso).getByText(UNO)).toBeInTheDocument();
    expect(within(aviso).getByText('Cañuelas (CP 1814)')).toBeInTheDocument();
    expect(screen.getByLabelText(`Seleccionar envío ${UNO}`)).toBeChecked();
    expect(screen.getByLabelText(`Seleccionar envío ${DOS}`)).not.toBeChecked();
    fireEvent.click(within(aviso).getByRole('button', { name: 'Cerrar aviso' }));
    expect(aviso).not.toBeInTheDocument();
  });

  it('also after overwriting the ones that had another logistics', async () => {
    conflictos = { sobrescribiria: 1 };
    await asignarLasDos();
    fireEvent.click(await screen.findByRole('button', { name: 'Sobrescribir todas' }));
    expect(await screen.findByRole('region', { name: 'Zonas que Elite Demo no hace' })).toBeInTheDocument();
  });

  it('with every one assigned there is no notice', async () => {
    respuesta = { ok: true, actualizadas: 2, salteadas: 0, fuera_de_zona: [] };
    await asignarLasDos();
    await waitFor(() => expect(screen.getByLabelText(`Seleccionar envío ${UNO}`)).not.toBeChecked());
    expect(screen.queryByRole('region', { name: /Zonas que/ })).not.toBeInTheDocument();
  });
});
