import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TabCodigosPostales from './TabCodigosPostales';
import api from '../services/api';

let permisos;
vi.mock('../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: (p) => permisos.includes(p) }) }));
vi.mock('../services/api', () => ({ default: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));

const cp = (codigo_postal, barrio, cordon, cantidad_envios = 1) => ({
  codigo_postal, barrio, localidad: barrio, barrio_a_mano: false, cordon, cantidad_envios,
});
const CPS = [
  cp('1082', 'Balvanera', 'CABA', 5),
  cp('1083', 'Balvanera', 'CABA', 2),
  cp('1814', 'Cañuelas', 'Cordón 3', 4),
  cp('1629', 'Pilar', 'Cordón 3', 1),
  cp('9999', null, null, 1),
];
let elite;

beforeEach(() => {
  vi.clearAllMocks();
  permisos = ['envios_flex.ver_codigos_postales', 'envios_flex.gestionar_logisticas'];
  elite = [];
  api.get.mockImplementation(async (url) => {
    if (url === '/codigos-postales') return { data: CPS };
    if (url === '/codigos-postales/estadisticas') return { data: { total_cps: 5, sin_asignar: 1, por_cordon: { CABA: 2 } } };
    if (url === '/logisticas-zonas') {
      return {
        data: {
          logisticas: [{ id: 1, nombre: 'ELITE', apagados: elite }, { id: 2, nombre: 'COLO', apagados: [] }],
          codigos_postales: CPS,
        },
      };
    }
    return { data: [{ id: 1, logistica: 'ELITE', hace: false, descripcion: 'Cañuelas (Cordón 3), CP 1814', usuario: 'Ana Inventada', fecha: '2026-12-28T20:00:00Z' }] };
  });
  api.put.mockImplementation(async (url, body) => {
    const set = new Set(elite);
    const cambiados = body.codigos_postales.filter((c) => set.has(c) === body.hace);
    body.codigos_postales.forEach((c) => (body.hace ? set.delete(c) : set.add(c)));
    elite = [...set].sort();
    return { data: { cambiados, apagados: elite } };
  });
});

const abrirMatriz = async (user) => {
  render(<TabCodigosPostales />);
  await user.click(screen.getByRole('button', { name: 'Zonas por logística' }));
  await screen.findByRole('table', { name: 'Matriz de logísticas y zonas' });
};
const casilla = (nombre) => screen.getByRole('checkbox', { name: nombre });

describe('Códigos postales by cordón and barrio', () => {
  it('opens a cordón and then a barrio; what has no cordón is in sight', async () => {
    const user = userEvent.setup();
    render(<TabCodigosPostales />);
    await user.click(await screen.findByRole('button', { name: /^CABA/ }));
    expect(screen.getByRole('button', { name: /^Sin asignar 0 barrios/ })).toBeInTheDocument();
    expect(screen.queryByText('1082')).toBeNull();
    await user.click(screen.getByRole('button', { name: /^Balvanera/ }));
    expect(screen.getByText('1082')).toBeInTheDocument();
    expect(screen.queryByText('1814')).toBeNull();
  });

  it('the search still finds a CP by its number, open', async () => {
    const user = userEvent.setup();
    render(<TabCodigosPostales />);
    await screen.findByRole('button', { name: /^CABA/ });
    await user.type(screen.getByPlaceholderText('Buscar CP o barrio...'), '1083');
    expect(screen.getByText('1083')).toBeInTheDocument();
    expect(screen.queryByText('1082')).toBeNull();
    expect(screen.getByText('Mostrando 1 códigos postales')).toBeInTheDocument();
  });

  it('renaming a barrio writes all of its postal codes, also the ones a search hides', async () => {
    const user = userEvent.setup();
    render(<TabCodigosPostales />);
    await screen.findByRole('button', { name: /^CABA/ });
    await user.type(screen.getByPlaceholderText('Buscar CP o barrio...'), '1083');
    await user.click(screen.getByRole('button', { name: 'Cambiar el nombre de Balvanera' }));
    const campo = screen.getByRole('combobox', { name: 'Barrio' });
    await user.clear(campo);
    await user.type(campo, 'Once');
    await user.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/codigos-postales/barrio', { codigos_postales: ['1082', '1083'], barrio: 'Once', barrio_entero: { cordon: 'CABA', barrio: 'Balvanera' } }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });
});

describe('Zonas por logística', () => {
  it('ELITE without Cañuelas: off in one click, half tick on its cordón, nobody else changes, and Deshacer', async () => {
    const user = userEvent.setup();
    await abrirMatriz(user);
    await user.click(screen.getByRole('button', { name: /^Cordón 3/ }));
    await user.click(casilla('ELITE hace Cañuelas, Cordón 3'));
    expect(api.put).toHaveBeenCalledWith('/logisticas-zonas/1', { codigos_postales: ['1814'], hace: false });
    await waitFor(() => expect(casilla('ELITE hace Cañuelas, Cordón 3')).not.toBeChecked());
    expect(casilla('ELITE hace Cordón 3').indeterminate).toBe(true);
    expect(casilla('ELITE hace Pilar, Cordón 3')).toBeChecked();
    expect(casilla('COLO hace Cañuelas, Cordón 3')).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Deshacer' }));
    await waitFor(() => expect(casilla('ELITE hace Cañuelas, Cordón 3')).toBeChecked());
  });

  it('a click on a half ticked cordón turns all on, and Deshacer brings back only what was off', async () => {
    elite = ['1814'];
    const user = userEvent.setup();
    await abrirMatriz(user);
    await user.click(casilla('ELITE hace Cordón 3'));
    await waitFor(() => expect(casilla('ELITE hace Cordón 3')).toBeChecked());
    await user.click(screen.getByRole('button', { name: 'Deshacer' }));
    expect(api.put).toHaveBeenLastCalledWith('/logisticas-zonas/1', { codigos_postales: ['1814'], hace: false });
  });

  it('Deshacer does not turn on what another person turned off after this screen loaded', async () => {
    const user = userEvent.setup();
    await abrirMatriz(user);
    elite = ['1814']; // somebody else, on another computer: this screen still shows Cañuelas as done
    await user.click(casilla('ELITE hace Cordón 3'));
    await user.click(await screen.findByRole('button', { name: 'Deshacer' }));
    expect(api.put).toHaveBeenLastCalledWith('/logisticas-zonas/1', { codigos_postales: ['1629'], hace: true });
    await waitFor(() => expect(casilla('ELITE hace Cordón 3').indeterminate).toBe(true));
    expect(elite).toEqual(['1814']);
  });

  it('a refused change leaves the tick as it was and says so', async () => {
    api.put.mockRejectedValueOnce({ response: { data: { detail: 'Logística no encontrada o inactiva' } } });
    const user = userEvent.setup();
    await abrirMatriz(user);
    await user.click(casilla('ELITE hace CABA'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Logística no encontrada o inactiva');
    expect(casilla('ELITE hace CABA')).toBeChecked();
  });

  it('without the permission to manage logísticas it is read only, history included', async () => {
    permisos = ['envios_flex.ver_codigos_postales'];
    const user = userEvent.setup();
    await abrirMatriz(user);
    expect(casilla('ELITE hace CABA')).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Historial' }));
    expect(await screen.findByText('Cañuelas (Cordón 3), CP 1814')).toBeInTheDocument();
    expect(screen.getByText(/Ana Inventada/)).toBeInTheDocument();
  });

  it('a refresh that read before a change never brings the old tick back', async () => {
    const user = userEvent.setup();
    await abrirMatriz(user);
    const leer = api.get.getMockImplementation();
    const vieja = await leer('/logisticas-zonas');
    let soltar;
    api.get.mockImplementationOnce(() => new Promise((resolve) => (soltar = () => resolve(vieja))));
    await user.click(screen.getByRole('button', { name: 'Actualizar' }));
    await user.click(casilla('ELITE hace CABA'));
    await waitFor(() => expect(casilla('ELITE hace CABA')).not.toBeChecked());
    await act(async () => soltar());
    expect(casilla('ELITE hace CABA')).not.toBeChecked();
  });
});
