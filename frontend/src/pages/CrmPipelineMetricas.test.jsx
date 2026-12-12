/**
 * CRM → Métricas del pipeline (D4b PR 6, crm-d4-plan.md §8b): close rate and funnel per seller and creation month from
 * `GET /crm/pipeline/metricas`, the team total per month with crm.ver_equipo. Mocked API; invented sellers and amounts.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import CrmPipelineMetricas from './CrmPipelineMetricas';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const ETAPAS = [
  { id: 1, nombre: 'Cotizado', orden: 1, probabilidad: 25, resultado: 'abierta', activa: true },
  { id: 2, nombre: 'Negociación', orden: 2, probabilidad: 50, resultado: 'abierta', activa: true },
  { id: 3, nombre: 'Ganado', orden: 3, probabilidad: 100, resultado: 'ganada', activa: true },
  { id: 4, nombre: 'Perdido', orden: 4, probabilidad: 0, resultado: 'perdida', activa: true },
];
const conteo = (extra) => ({
  total: 0,
  abiertas: 0,
  ganadas: 0,
  perdidas: 0,
  tasa_cierre: null,
  monto_total: '0',
  monto_ganado: '0',
  monto_ponderado_abierto: '0',
  por_etapa: [],
  ...extra,
});
const METRICAS = {
  desde: '2026-07',
  hasta: '2026-12',
  etapas: ETAPAS,
  filas: [
    {
      ...conteo({
        mes: '2026-11',
        total: 5,
        abiertas: 2,
        ganadas: 2,
        perdidas: 1,
        tasa_cierre: 2 / 3,
        monto_total: '10500.00',
        monto_ganado: '3500.00',
        monto_ponderado_abierto: '1250.00',
        por_etapa: [
          { etapa_id: 1, cantidad: 1, monto: '1000.00' },
          { etapa_id: 3, cantidad: 2, monto: '3500.00' },
        ],
      }),
      usuario_id: 1,
      vendedor: 'Vendedora Ana',
    },
    { ...conteo({ mes: '2026-12', total: 1, abiertas: 1 }), usuario_id: 1, vendedor: 'Vendedora Ana' },
  ],
  totales: [conteo({ mes: '2026-11', total: 5, ganadas: 2, perdidas: 1, tasa_cierre: 2 / 3 }), conteo({ mes: '2026-12', total: 1 })],
};

let respuesta;
afterEach(() => vi.useRealTimers());
beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-10T15:00:00Z'));
  perms.granted = ['crm.oportunidades'];
  respuesta = METRICAS;
  api.get.mockImplementation((url) =>
    Promise.resolve({ data: url === '/crm/vendedores' ? { items: [{ usuario_id: 1, nombre: 'Vendedora Ana' }] } : respuesta }),
  );
});

const abrir = () =>
  render(
    <MemoryRouter>
      <CrmPipelineMetricas />
    </MemoryRouter>,
  );
const tabla = (nombre) => screen.findByRole('table', { name: nombre });
const filaDe = (t, texto) => within(t).getAllByRole('row').find((tr) => tr.textContent.includes(texto));

describe('CrmPipelineMetricas', () => {
  it('opens on the last six months from the metrics API', async () => {
    abrir();
    await tabla('Tasa de cierre');
    expect(api.get).toHaveBeenCalledWith('/crm/pipeline/metricas', { params: { desde: '2026-07', hasta: '2026-12' } });
    expect(screen.getByLabelText('Desde')).toHaveValue('2026-07');
    expect(screen.getByLabelText('Hasta')).toHaveValue('2026-12');
  });

  it('shows the close rate per seller and month, and "—" with nothing closed', async () => {
    abrir();
    const t = await tabla('Tasa de cierre');
    const nov = filaDe(t, 'nov 2026');
    expect(nov).toHaveTextContent('Vendedora Ana');
    expect(nov).toHaveTextContent('67 %');
    expect(nov).toHaveTextContent('$ 10.500');
    expect(nov).toHaveTextContent('$ 3.500');
    expect(nov).toHaveTextContent('$ 1.250');
    expect(filaDe(t, 'dic 2026')).toHaveTextContent('—');
  });

  it('shows the funnel by current stage in stage order, only the stages with opportunities', async () => {
    abrir();
    const t = await tabla('Embudo por etapa');
    expect(within(t).getAllByRole('columnheader').map((th) => th.textContent)).toEqual([
      'Mes',
      'Vendedor',
      'Cotizado',
      'Ganado',
    ]);
    expect(filaDe(t, 'nov 2026')).toHaveTextContent('1 · $ 1.000');
    expect(filaDe(t, 'nov 2026')).toHaveTextContent('2 · $ 3.500');
  });

  it('adds the team total and the seller filter only with the team permission', async () => {
    abrir();
    await tabla('Tasa de cierre');
    expect(screen.queryByText('Equipo')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Vendedor')).not.toBeInTheDocument();
  });

  it('reads one seller with the team permission', async () => {
    perms.granted = ['crm.oportunidades', 'crm.ver_equipo'];
    abrir();
    const t = await tabla('Tasa de cierre');
    expect(filaDe(t, 'Equipo')).toBeInTheDocument();
    await screen.findByRole('option', { name: 'Vendedora Ana' });
    fireEvent.change(screen.getByLabelText('Vendedor'), { target: { value: '1' } });
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/crm/pipeline/metricas', {
        params: { desde: '2026-07', hasta: '2026-12', usuario_id: '1' },
      }),
    );
  });

  it('never asks for a range over 12 months, inverted or in the future', async () => {
    abrir();
    await tabla('Tasa de cierre');
    const llamadas = api.get.mock.calls.length;
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2025-11' } }); // 14 months
    fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: '2027-01' } }); // future
    fireEvent.change(screen.getByLabelText('Hasta'), { target: { value: '2026-06' } }); // before desde
    expect(screen.getByLabelText('Desde')).toHaveValue('2026-07');
    expect(screen.getByLabelText('Hasta')).toHaveValue('2026-12');
    expect(api.get.mock.calls.length).toBe(llamadas);
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2026-01' } }); // exactly 12
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/crm/pipeline/metricas', { params: { desde: '2026-01', hasta: '2026-12' } }),
    );
  });

  it('announces loading and shows the API error', async () => {
    api.get.mockRejectedValueOnce({ response: { data: { detail: 'El rango no puede superar 12 meses' } } });
    abrir();
    expect(screen.getByRole('status')).toHaveTextContent('Cargando…');
    expect(await screen.findByRole('alert')).toHaveTextContent('El rango no puede superar 12 meses');
  });

  it('says so when there are no opportunities in the range', async () => {
    respuesta = { ...METRICAS, filas: [], totales: [] };
    abrir();
    expect(await screen.findByText('No hay oportunidades creadas en estos meses.')).toBeInTheDocument();
  });
});
