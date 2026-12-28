/**
 * "Ver etiquetas de mañana" (owner, 28/12): the next dispatch day has its own list, never mixed with today's, and what
 * ML has not enabled yet is apart and is never printed. Invented data.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, within, fireEvent, waitFor } from '@testing-library/react';
import TabEtiquetasML from './TabEtiquetasML';
import api from '../services/api';
import { listarImpresoras, printZpl } from '../services/zebraPrint';
import { mlPublicationsPresetsAPI } from '../services/mlPublicationsPresets';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../services/zebraPrint', () => ({
  printZpl: vi.fn(),
  descargarZpl: vi.fn(),
  listarImpresoras: vi.fn(),
  guardarImpresora: vi.fn(),
  impresoraGuardada: vi.fn(() => null),
}));
vi.mock('../services/mlPublicationsPresets', () => ({
  mlPublicationsPresetsAPI: { list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
}));
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => false }) }));

const LISTA = '/preparacion/etiquetas-ml';
const PROXIMO = '/preparacion/etiquetas-ml/proximo-dia';
const HOY = '2026-12-28';
const MANANA = '2026-12-29';

const envio = (id, extra = {}) => ({
  shipment_id: id,
  fecha_despacho: HOY,
  tipo: 'flex',
  domicilio: 'particular',
  zona: 'caba',
  impreso: false,
  sin_habilitar: false,
  productos: [{ codigo: 'R1', descripcion: 'Router', cantidad: 1 }],
  unidades: 1,
  grupo: 'R1',
  tamano: 'chico',
  ...extra,
});

let proximo;
let deManana;
let responderHoy;

beforeEach(() => {
  vi.clearAllMocks();
  // Monday 28/12, 17:05 in Argentina. Only the clock: the timers stay real.
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-28T20:05:00Z') });
  proximo = { fecha: MANANA, para_imprimir: 45, impresas: 0, sin_habilitar: 0 };
  deManana = [envio('21', { fecha_despacho: MANANA }), envio('22', { fecha_despacho: MANANA })];
  responderHoy = async () => ({ data: [envio('11')] });
  api.get.mockImplementation(async (url, { params } = {}) => {
    if (url === PROXIMO) return { data: proximo };
    if (url === LISTA) return params.fecha_despacho ? { data: deManana } : responderHoy();
    return { data: [] };
  });
  api.post.mockResolvedValue({ data: { zpl: 'Z', impresos: ['21', '22'], errores: [], carga_activa: false } });
  printZpl.mockResolvedValue({ method: 'zebra', success: true });
  listarImpresoras.mockResolvedValue({ estado: 'ok', impresoras: [{ uid: 'z1', name: 'ZD420' }] });
  mlPublicationsPresetsAPI.list.mockResolvedValue([]);
});

afterEach(() => vi.useRealTimers());

const boton = (name) => screen.findByRole('button', { name });
const abrirProducto = async () => fireEvent.click(await boton(/Ver envíos de/));

describe('Ver etiquetas de mañana', () => {
  it('says how many there are, shows only that day clearly marked, and goes back', async () => {
    render(<TabEtiquetasML />);
    await abrirProducto();
    expect(screen.getByLabelText('Seleccionar envío 11')).toBeInTheDocument();

    fireEvent.click(await boton('Ver etiquetas de mañana (45)'));
    await screen.findByLabelText('Seleccionar envío 21');
    expect(screen.queryByLabelText('Seleccionar envío 11')).not.toBeInTheDocument();
    expect(screen.getByText('Estás viendo las etiquetas de mañana')).toBeInTheDocument();
    expect(screen.getByText('martes 29/12: 45 para imprimir')).toBeInTheDocument();

    fireEvent.click(await boton('Ver las de hoy'));
    await screen.findByLabelText('Seleccionar envío 11');
    expect(screen.queryByLabelText('Seleccionar envío 21')).not.toBeInTheDocument();
    expect(screen.queryByText(/Estás viendo las etiquetas/)).not.toBeInTheDocument();
  });

  it('prints them for tomorrow, saying to the server which day the list is of', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await boton('Flex'));
    fireEvent.click(await boton(/^Ver etiquetas de mañana/));
    fireEvent.click(await boton('Imprimir lote chico'));
    expect(await screen.findByLabelText('Mañana')).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(api.post.mock.calls[0]).toEqual([
      '/preparacion/etiquetas-ml/imprimir',
      expect.objectContaining({
        shipment_ids: ['21', '22'],
        fecha_despacho: MANANA,
        fecha_envio: MANANA,
        filtros: expect.objectContaining({ fecha_despacho: MANANA }),
      }),
    ]);
  });

  it("today's print is as before: Hoy, and no other day", async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await boton('Flex'));
    fireEvent.click(await boton('Imprimir lote chico'));
    expect(await screen.findByLabelText('Hoy')).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir' }));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(api.post.mock.calls[0][1]).not.toHaveProperty('fecha_despacho');
    expect(api.post.mock.calls[0][1].fecha_envio).toBe(HOY);
  });

  it('names the day when tomorrow has none, and prints with that date', async () => {
    proximo = { fecha: '2027-01-02', para_imprimir: 1, impresas: 0, sin_habilitar: 0 };
    deManana = [envio('31', { fecha_despacho: '2027-01-02' })];
    render(<TabEtiquetasML />);
    fireEvent.click(await boton('Flex'));
    fireEvent.click(await boton('Ver etiquetas del sábado 02/01 (1)'));
    fireEvent.click(await boton('Imprimir lote chico'));
    expect(await screen.findByLabelText('Elegir fecha')).toBeChecked();
    expect(screen.getByLabelText('Fecha de envío')).toHaveValue('2027-01-02');
  });

  it('keeps the filters and the search in that view', async () => {
    render(<TabEtiquetasML />);
    fireEvent.click(await boton('Colecta'));
    fireEvent.click(await boton(/^Ver etiquetas de mañana/));
    fireEvent.change(screen.getByLabelText('Tamaño'), { target: { value: 'chico' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith(LISTA, {
        params: { fecha_despacho: MANANA, tipo: 'colecta', tamano: 'chico', incluir_impresos: false },
      }),
    );
    expect(api.get).toHaveBeenCalledWith(PROXIMO, { params: { tipo: 'colecta' } });
    fireEvent.change(screen.getByLabelText('Número de envío'), { target: { value: '21' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenCalledWith(LISTA, {
        params: { fecha_despacho: MANANA, tipo: 'colecta', buscar: '21' },
      }),
    );
  });

  it('lists apart what ML has not enabled, without anything to print it', async () => {
    proximo = { fecha: MANANA, para_imprimir: 2, impresas: 101, sin_habilitar: 1 };
    deManana = [...deManana, envio('29', { fecha_despacho: MANANA, sin_habilitar: true, habilita_el: MANANA })];
    render(<TabEtiquetasML />);
    fireEvent.click(await boton('Flex'));
    fireEvent.click(await boton(/^Ver etiquetas de mañana/));
    const aparte = await screen.findByRole('region', { name: 'ML todavía no la habilita' });
    expect(within(aparte).getByText('29')).toBeInTheDocument();
    expect(within(aparte).getByText('Se habilita el 29/12')).toBeInTheDocument();
    expect(within(aparte).queryByRole('button')).not.toBeInTheDocument();
    expect(within(aparte).queryByRole('checkbox')).not.toBeInTheDocument();
    expect(
      screen.getByText('martes 29/12: 2 para imprimir · 101 ya impresas · 1 que ML todavía no habilita'),
    ).toBeInTheDocument();
    fireEvent.click(await boton('Imprimir lote chico'));
    fireEvent.click(await boton('Imprimir'));
    await waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1].shipment_ids).toEqual(['21', '22']);
  });

  it("shows as printed the ones printed on ML's site, and they can be printed again", async () => {
    deManana = [envio('24', { fecha_despacho: MANANA, impreso: true })];
    render(<TabEtiquetasML />);
    fireEvent.click(await boton('Flex'));
    fireEvent.click(await boton(/^Ver etiquetas de mañana/));
    await abrirProducto();
    expect(screen.getByText('Impreso')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reimprimir envío 24' })).toBeEnabled();
  });

  it("a late answer of today's list never lands in tomorrow's", async () => {
    let soltar;
    responderHoy = () => new Promise((resolve) => (soltar = () => resolve({ data: [envio('11')] })));
    render(<TabEtiquetasML />);
    fireEvent.click(await boton(/^Ver etiquetas de mañana/));
    await abrirProducto();
    await act(async () => soltar());
    expect(screen.getByLabelText('Seleccionar envío 21')).toBeInTheDocument();
    expect(screen.queryByLabelText('Seleccionar envío 11')).not.toBeInTheDocument();
  });

  it('the day it says is always the one of the list on screen', async () => {
    const SABADO = '2027-01-02';
    proximo = { ...proximo, fecha: SABADO };
    deManana = [envio('31', { fecha_despacho: SABADO })];
    render(<TabEtiquetasML />);
    fireEvent.click(await boton(/^Ver etiquetas del/));
    const titulo = (await screen.findByText(/^Estás viendo las etiquetas del/)).textContent;
    await boton(/Ver envíos de/);
    // The next reading fails: Saturday's rows stay, and so does what they are.
    proximo = null;
    fireEvent.click(screen.getByRole('button', { name: 'Actualizar' }));
    expect(await screen.findByText('No se pudo cargar la lista')).toBeInTheDocument();
    expect(screen.getByText(titulo)).toBeInTheDocument();
    expect(await boton(/Ver envíos de/)).toBeInTheDocument();
  });

  it('the button stays when the count cannot be read, and the view says it failed', async () => {
    proximo = null;
    render(<TabEtiquetasML />);
    fireEvent.click(await boton('Ver etiquetas de mañana'));
    expect(await screen.findByText('No se pudo cargar la lista')).toBeInTheDocument();
    // It failed: nobody knows that there are none.
    expect(screen.queryByText(/^No hay etiquetas/)).not.toBeInTheDocument();
    fireEvent.click(await boton('Ver las de hoy'));
    expect(await boton('Imprimir lote chico')).toBeInTheDocument();
  });
});
