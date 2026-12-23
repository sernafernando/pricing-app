import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import api, { rrhhAPI } from '../services/api';
import Llamadas from './Llamadas';

const permisos = vi.hoisted(() => ({ actuales: [] }));
vi.mock('../services/api', () => ({
  default: { get: vi.fn(), post: vi.fn() },
  rrhhAPI: { listarEmpleados: vi.fn(), obtenerUnificacion: vi.fn(), guardarUnificacion: vi.fn() },
}));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (codigo) => permisos.actuales.includes(codigo) }),
}));

const VER = 'clientes.ver_registro_llamadas';
const TODOS = [VER, 'clientes.escuchar_llamadas', 'clientes.ver', 'clientes.editar_contacto', 'rrhh.ver', 'rrhh.unificar'];
const llamada = (extra) => ({
  anura_id: 1,
  fecha: '2026-12-22T15:00:00Z',
  direccion: 'entrante',
  resultado: 'atendida',
  quien: 'Vendedora Demo',
  es_persona: true,
  cuenta_id: 3,
  vinculable: false,
  linea: 'VENTAS (ext. 800)',
  recorrido: ['Preatendedor', 'VENTAS', 'Vendedora Demo'],
  numero: '1123456789',
  otra_punta: null,
  clientes: [{ cust_id: 100, nombre: 'CLIENTE UNO SA' }],
  hablado_seg: 200,
  espera_seg: 27,
  grabada: true,
  suelta: false,
  ...extra,
});
const FILAS = [
  llamada(),
  llamada({
    anura_id: 2,
    fecha: '2026-12-22T16:00:00Z',
    direccion: 'interna',
    quien: 'Recepcion',
    es_persona: false,
    cuenta_id: 5,
    vinculable: true,
    recorrido: ['Recepcion', 'DEPOSITO'],
    numero: null,
    otra_punta: 'DEPOSITO',
    clientes: [],
  }),
  llamada({ anura_id: 3, resultado: 'perdida', numero: '1155554444', clientes: [], grabada: false, hablado_seg: 0, suelta: true }),
];
const TOTALES = { llamadas: 2, atendidas: 2, perdidas: 0, buzon: 0, menu: 0, sueltas: 1, hablado_seg: 3675, hablado_promedio_seg: 200 };
const ACTUALIZACION = { leido_hasta: '2026-12-22T18:05:00Z', detenida: false, cada_minutos: 5, diferencias: [] };
let respuesta;

const listados = () => api.get.mock.calls.filter(([url]) => url === '/crm/llamadas').map(([, config]) => config.params);
const abrir = async (con = TODOS) => {
  permisos.actuales = con;
  render(
    <MemoryRouter>
      <Llamadas />
    </MemoryRouter>,
  );
  return screen.findByRole('table', { name: 'Registro de llamadas' });
};
const fila = (n) => within(screen.getByRole('table', { name: 'Registro de llamadas' })).getAllByRole('row')[n];

beforeEach(() => {
  vi.clearAllMocks();
  respuesta = { items: FILAS, totales: TOTALES, actualizacion: ACTUALIZACION };
  api.get.mockImplementation((url) => {
    if (url === '/crm/llamadas') return Promise.resolve({ data: respuesta });
    if (url === '/crm/llamadas/quienes')
      return Promise.resolve({
        data: [
          { valor: 'p1', nombre: 'Vendedora Demo', tipo: 'persona' },
          { valor: 'c5', nombre: 'Recepcion (ext. 400)', tipo: 'linea' },
        ],
      });
    if (url === '/crm/llamadas/clientes') return Promise.resolve({ data: [{ cust_id: 200, nombre: 'CLIENTE DOS' }] });
    return Promise.resolve({ data: new Blob(['x']) });
  });
  window.URL.createObjectURL = vi.fn(() => 'blob:audio');
  window.URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('Llamadas', () => {
  it('shows each call: Buenos Aires time, who, the path, the customer and the talk', async () => {
    await abrir();
    const uno = within(fila(1));
    expect(uno.getAllByRole('cell')[0]).toHaveTextContent('22/12/2026 12:00');
    expect(uno.getByText('Entrante')).toBeInTheDocument();
    expect(uno.getByText('Preatendedor → VENTAS → Vendedora Demo')).toBeInTheDocument();
    expect(uno.getByRole('link', { name: 'CLIENTE UNO SA' })).toHaveAttribute('href', '/clientes?cliente=100');
    expect(uno.getByText('3:20')).toBeInTheDocument();
    expect(uno.getByText('0:27')).toBeInTheDocument();
    expect(within(fila(2)).getByText('Interna')).toBeInTheDocument();
    expect(within(fila(2)).getByText('DEPOSITO')).toBeInTheDocument();
    expect(within(fila(3)).getByText('Perdida')).toBeInTheDocument();
    expect(within(fila(3)).getByText('Sin grabación')).toBeInTheDocument();
    expect(within(fila(3)).getByText('Tramo sin unir')).toBeInTheDocument();
  });

  it('shows the totals of the filter and how often it reads', async () => {
    await abrir();
    expect(screen.getByText('1:01:15')).toBeInTheDocument();
    expect(screen.getByText('Además hay 1 tramo sin unir en la lista: no suma en estos totales.')).toBeInTheDocument();
    expect(screen.getByText('1-3 de 3 filas')).toBeInTheDocument(); // the loose leg is still in the list
    expect(screen.getByText(/se leen de Anura cada 5 minutos.*Última lectura: 15:05/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says since when the reading is stopped', async () => {
    respuesta = { ...respuesta, actualizacion: { ...ACTUALIZACION, detenida: true } };
    await abrir();
    expect(screen.getByRole('alert')).toHaveTextContent('Lectura detenida desde el 22/12/2026 a las 15:05.');
    expect(screen.queryByText(/Última lectura/)).not.toBeInTheDocument();
  });

  it('names the days that do not match Anura', async () => {
    respuesta = {
      ...respuesta,
      actualizacion: { ...ACTUALIZACION, diferencias: [{ dia: '2026-12-21', anura: 40, pricing: 38 }] },
    };
    await abrir();
    expect(screen.getByText(/21\/12\/2026 \(Anura 40, Pricing 38\)/)).toBeInTheDocument();
  });

  it('sends the filters, the sort and the page to the API, back on the first page after a filter', async () => {
    respuesta = { ...respuesta, totales: { ...TOTALES, llamadas: 120 } };
    await abrir();
    fireEvent.click(screen.getByRole('button', { name: 'Página 2' }));
    await waitFor(() => expect(listados().at(-1)).toMatchObject({ offset: 50, limit: 50 }));
    fireEvent.change(screen.getByLabelText('Quién'), { target: { value: 'c5' } });
    fireEvent.change(screen.getByLabelText('Resultado'), { target: { value: 'perdida' } });
    fireEvent.click(screen.getByLabelText('Con grabación'));
    fireEvent.click(screen.getByRole('button', { name: 'Hablado' }));
    await waitFor(() =>
      expect(listados().at(-1)).toMatchObject({
        quien: 'c5',
        resultado: 'perdida',
        grabada: true,
        orden: 'hablado',
        descendente: true,
        offset: 0,
      }),
    );
    expect(listados().at(-1)).not.toHaveProperty('direccion');
  });

  it('searches from three characters on', async () => {
    await abrir();
    const buscador = screen.getByLabelText('Cliente o número');
    fireEvent.change(buscador, { target: { value: 'cl' } });
    await waitFor(() => expect(listados().length).toBeGreaterThan(1));
    expect(listados().at(-1)).not.toHaveProperty('q');
    fireEvent.change(buscador, { target: { value: 'cliente' } });
    await waitFor(() => expect(listados().at(-1)).toMatchObject({ q: 'cliente' }));
  });

  it('plays one recording at a time, with pause, seek and speed', async () => {
    await abrir();
    fireEvent.click(within(fila(1)).getByRole('button', { name: /Escuchar/ }));
    const grupo = await within(fila(1)).findByRole('group', { name: 'Grabación del 22/12/2026 12:00' });
    expect(api.get).toHaveBeenCalledWith('/crm/llamadas/1/grabacion', expect.objectContaining({ responseType: 'blob' }));
    const audio = grupo.querySelector('audio');
    fireEvent.play(audio);
    fireEvent.click(within(grupo).getByRole('button', { name: 'Pausar' }));
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();
    fireEvent.change(within(grupo).getByRole('slider', { name: 'Posición' }), { target: { value: '90' } });
    expect(audio.currentTime).toBe(90);
    expect(within(grupo).getByText('1:30 / 3:20')).toBeInTheDocument();
    fireEvent.change(within(grupo).getByLabelText('Velocidad'), { target: { value: '1.5' } });
    expect(audio.playbackRate).toBe(1.5);

    fireEvent.click(within(fila(2)).getByRole('button', { name: /Escuchar/ }));
    await within(fila(2)).findByRole('group');
    expect(screen.getAllByRole('group', { name: /Grabación/ })).toHaveLength(1);
    expect(window.URL.revokeObjectURL).toHaveBeenCalledWith('blob:audio');
  });

  it('says when a recording cannot be played', async () => {
    await abrir();
    api.get.mockRejectedValueOnce(new Error('502'));
    fireEvent.click(within(fila(1)).getByRole('button', { name: /Escuchar/ }));
    expect(await within(fila(1)).findByRole('alert')).toHaveTextContent('No se pudo reproducir');
    fireEvent.click(within(fila(1)).getByRole('button', { name: 'Reintentar' }));
    expect(await within(fila(1)).findByRole('group')).toBeInTheDocument();
  });

  it('with the log only: no player and no linking', async () => {
    await abrir([VER]);
    expect(within(fila(1)).getByText('Grabada')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Escuchar/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Vincular/ })).not.toBeInTheDocument();
  });

  it('links a number to the customer picked and reads again', async () => {
    api.post.mockResolvedValue({ data: {} });
    await abrir();
    const antes = listados().length;
    fireEvent.click(within(fila(3)).getByRole('button', { name: 'Vincular a un cliente' }));
    fireEvent.change(screen.getByLabelText('Nombre del cliente'), { target: { value: 'dos' } });
    fireEvent.click(await screen.findByRole('button', { name: /CLIENTE DOS/ }));
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/clientes/200/contactos', { tipo: 'telefono', valor: '1155554444' }),
    );
    await waitFor(() => expect(listados().length).toBeGreaterThan(antes));
  });

  it('adds the interno to a legajo keeping every link it had', async () => {
    rrhhAPI.listarEmpleados.mockResolvedValue({
      data: { items: [{ id: 9, nombre: 'Persona', apellido: 'Inventada', legajo: '12' }] },
    });
    rrhhAPI.obtenerUnificacion.mockResolvedValue({
      data: { usuario_id: 4, sm_id: 7, whatsapp: [{ phone_id: 'L1' }], internos: [{ cuenta_id: 8, nombre: 'Otro' }] },
    });
    rrhhAPI.guardarUnificacion.mockResolvedValue({ data: {} });
    await abrir();
    fireEvent.click(within(fila(2)).getByRole('button', { name: 'Vincular a una persona' }));
    fireEvent.change(screen.getByLabelText('Nombre de la persona'), { target: { value: 'inven' } });
    fireEvent.click(await screen.findByRole('button', { name: /Persona Inventada/ }));
    await waitFor(() =>
      expect(rrhhAPI.guardarUnificacion).toHaveBeenCalledWith(9, {
        sm_id: 7,
        phone_ids: ['L1'],
        anura_cuenta_ids: [8, 5],
        mover: false,
      }),
    );
  });

  it('reads again every minute, but not while a recording sounds', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await abrir();
    const antes = listados().length;
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(listados().length).toBe(antes + 1);
    fireEvent.click(within(fila(1)).getByRole('button', { name: /Escuchar/ }));
    const grupo = await within(fila(1)).findByRole('group');
    fireEvent.play(grupo.querySelector('audio'));
    const alSonar = listados().length;
    await act(() => vi.advanceTimersByTimeAsync(180_000));
    expect(listados().length).toBe(alSonar);
    fireEvent.ended(grupo.querySelector('audio'));
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(listados().length).toBe(alSonar + 1);
    expect(within(fila(1)).getByRole('group')).toBeInTheDocument(); // the player stays, to hear it again
    expect(api.get.mock.calls.filter(([url]) => url === '/crm/llamadas/quienes')).toHaveLength(1);
  });

  it('does not read a long period again by itself, and says so', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await abrir();
    fireEvent.click(screen.getByTitle('Seleccionar rango personalizado'));
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2023-05-10' } });
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar' }));
    await waitFor(() => expect(listados().at(-1)).toMatchObject({ desde: '2023-05-10' }));
    const antes = listados().length;
    await act(() => vi.advanceTimersByTimeAsync(180_000));
    expect(listados().length).toBe(antes);
    expect(screen.getByText(/más de 3 meses la lista no se actualiza sola/)).toBeInTheDocument();
  });

  it('exports the filter, not the page', async () => {
    const clic = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    await abrir();
    fireEvent.change(screen.getByLabelText('Dirección'), { target: { value: 'saliente' } });
    fireEvent.click(screen.getByRole('button', { name: 'Exportar a Excel' }));
    await waitFor(() => expect(clic).toHaveBeenCalled());
    const [, config] = api.get.mock.calls.find(([url]) => url === '/crm/llamadas/exportar');
    expect(config.params).toMatchObject({ direccion: 'saliente' });
    expect(config.params).not.toHaveProperty('limit');
  });

  it('shows the API error', async () => {
    api.get.mockRejectedValue({ response: { data: { error: { message: 'Sin permiso' } } } });
    permisos.actuales = [VER];
    render(
      <MemoryRouter>
        <Llamadas />
      </MemoryRouter>,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('Sin permiso');
  });
});
