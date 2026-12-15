/**
 * The Cumpleaños screen is back (owner, 2026-12-15): it lists the month's birthdays the API returns
 * (`GET /rrhh/cumpleanos`, mocked here). Invented names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { rrhhAPI } from '../services/api';
import RRHHCumpleanos from './RRHHCumpleanos';

vi.mock('../services/api', () => ({ rrhhAPI: { listarCumpleanosMes: vi.fn() } }));

const hoy = new Date();
const MES = hoy.getMonth() + 1;
const ANIO = hoy.getFullYear();
const CUMPLES = [
  { empleado_id: 1, nombre: 'Ana María', apellido: 'Demo Uno', legajo: '1', area: 'Depósito', puesto: null, dia: 3, mes: MES, edad: 30 },
  { empleado_id: 2, nombre: 'Beto', apellido: 'Ficticio', legajo: '2', area: null, puesto: 'Armador', dia: 21, mes: MES, edad: null },
];

beforeEach(() => {
  vi.clearAllMocks();
  rrhhAPI.listarCumpleanosMes.mockResolvedValue({ data: CUMPLES });
});

describe('RRHHCumpleanos', () => {
  it('asks the API for the current month and lists its birthdays', async () => {
    render(<RRHHCumpleanos />);

    const lista = (await screen.findByRole('heading', { name: /Cumpleaños de / })).parentElement;
    expect(rrhhAPI.listarCumpleanosMes).toHaveBeenCalledWith({ mes: MES, anio: ANIO });
    expect(screen.getByText('2 este mes')).toBeInTheDocument();
    expect(within(lista).getByText('Demo Uno, Ana María')).toBeInTheDocument();
    expect(within(lista).getByText('Depósito — Cumple 30 años')).toBeInTheDocument();
    expect(within(lista).getByText('Ficticio, Beto')).toBeInTheDocument();
    expect(within(lista).getByText('Armador')).toBeInTheDocument();
  });

  it('moves to the next month and asks for it', async () => {
    render(<RRHHCumpleanos />);
    await screen.findByText('2 este mes');

    await userEvent.setup().click(screen.getByRole('button', { name: 'Mes siguiente' }));

    const siguiente = MES === 12 ? { mes: 1, anio: ANIO + 1 } : { mes: MES + 1, anio: ANIO };
    expect(rrhhAPI.listarCumpleanosMes).toHaveBeenLastCalledWith(siguiente);
  });
});
