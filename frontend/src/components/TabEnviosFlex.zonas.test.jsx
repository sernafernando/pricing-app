/**
 * Envíos Flex: a mass assignment leaves out the shipments of zones that logistics does not do, says how many and which,
 * and keeps them ticked to choose another one or to assign them all the same. One by one it asks (owner, 28/12: never
 * a lock). Invented data.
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

  it('brings the notice into view: it is over the list, and the bar of the ticked ones is at the bottom', async () => {
    const scroll = vi.fn();
    HTMLElement.prototype.scrollIntoView = scroll;
    await asignarLasDos();
    const aviso = await screen.findByRole('region', { name: 'Zonas que Elite Demo no hace' });
    expect(scroll.mock.instances).toEqual([aviso]);
    delete HTMLElement.prototype.scrollIntoView;
  });

  it('"Asignar igual" assigns the ones that were left out, and only those', async () => {
    await asignarLasDos();
    respuesta = { ok: true, actualizadas: 1, salteadas: 0, fuera_de_zona: [] };
    fireEvent.click(await screen.findByRole('button', { name: 'Asignar igual' }));
    await waitFor(() => expect(screen.queryByRole('region', { name: /Zonas que/ })).not.toBeInTheDocument());
    expect(api.put).toHaveBeenLastCalledWith('/etiquetas-envio/asignar-masivo', {
      shipping_ids: [UNO],
      logistica_id: 3,
      solo_sin_logistica: true,
      asignar_igual: true,
    });
    expect(screen.getByLabelText(`Seleccionar envío ${UNO}`)).not.toBeChecked();
  });

  it('one that was given another logistics by hand leaves the notice', async () => {
    await asignarLasDos();
    await screen.findByRole('region', { name: 'Zonas que Elite Demo no hace' });
    const fila = screen.getByLabelText(`Seleccionar envío ${UNO}`).closest('tr');
    const selector = within(fila).getAllByRole('combobox').find((s) => within(s).queryByRole('option', { name: 'Elite Demo' }));
    fireEvent.change(selector, { target: { value: '' } });
    await waitFor(() => expect(screen.queryByRole('region', { name: /Zonas que/ })).not.toBeInTheDocument());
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

describe('Envíos Flex: one label of a zone the logistics does not do', () => {
  const URL_UNO = `/etiquetas-envio/${UNO}/logistica`;
  const fila = () => screen.getByLabelText(`Seleccionar envío ${UNO}`).closest('tr');
  const selector = () => within(fila()).getAllByRole('combobox').find((s) => within(s).queryByRole('option', { name: 'Elite Demo' }));

  async function elegirElite() {
    api.put.mockRejectedValueOnce({ response: { status: 409, data: { error: { code: 'FUERA_DE_ZONA', message: 'Elite Demo no hace Cañuelas (CP 1814).', logistica: 'Elite Demo', zona: 'Cañuelas (CP 1814)' } } } });
    render(<TabEnviosFlex />);
    await screen.findByLabelText(`Seleccionar envío ${UNO}`);
    await waitFor(() => expect(selector()).toBeDefined());
    fireEvent.change(selector(), { target: { value: '3' } });
    const pregunta = await screen.findByRole('alertdialog', { name: 'Elite Demo no hace Cañuelas (CP 1814)' });
    expect(pregunta).toHaveTextContent(UNO);
    return pregunta;
  }

  it('asks, and "Asignar igual" assigns it', async () => {
    const pregunta = await elegirElite();
    fireEvent.click(within(pregunta).getByRole('button', { name: 'Asignar igual' }));
    await waitFor(() => expect(selector()).toHaveValue('3'));
    expect(api.put.mock.calls).toEqual([
      [URL_UNO, { logistica_id: 3 }],
      [URL_UNO, { logistica_id: 3, asignar_igual: true }],
    ]);
    expect(pregunta).not.toBeInTheDocument();
  });

  it('two at once are asked one after the other, and neither is lost', async () => {
    api.put.mockImplementation(async (_url, { asignar_igual: igual }) => {
      if (igual) return { data: { ok: true } };
      throw { response: { status: 409, data: { error: { code: 'FUERA_DE_ZONA', message: '', logistica: 'Elite Demo', zona: 'Cañuelas (CP 1814)' } } } };
    });
    render(<TabEnviosFlex />);
    const de = (id) =>
      within(screen.getByLabelText(`Seleccionar envío ${id}`).closest('tr'))
        .getAllByRole('combobox')
        .find((s) => within(s).queryByRole('option', { name: 'Elite Demo' }));
    await screen.findByLabelText(`Seleccionar envío ${UNO}`);
    await waitFor(() => expect(de(UNO)).toBeDefined());
    fireEvent.change(de(UNO), { target: { value: '3' } });
    fireEvent.change(de(DOS), { target: { value: '3' } });
    expect(await screen.findByRole('alertdialog')).toHaveTextContent(UNO);
    screen.getByRole('button', { name: 'Asignar igual' }).focus();
    fireEvent.click(screen.getByRole('button', { name: 'Asignar igual' }));
    await waitFor(() => expect(screen.getByRole('alertdialog')).toHaveTextContent(DOS));
    // No button of the second one has the focus: an Enter does not answer it.
    expect(screen.getByRole('alertdialog')).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Asignar igual' }));
    await waitFor(() => expect(de(DOS)).toHaveValue('3'));
    expect(de(UNO)).toHaveValue('3');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  });

  it('"Elegir otra" leaves it as it was', async () => {
    const pregunta = await elegirElite();
    fireEvent.click(within(pregunta).getByRole('button', { name: 'Elegir otra' }));
    await waitFor(() => expect(pregunta).not.toBeInTheDocument());
    expect(selector()).toHaveValue('');
    expect(api.put).toHaveBeenCalledTimes(1);
  });
});
