/**
 * D3d: the "Ingresos" filter (nuevos ingresos / reingresos, with its period) narrows every bulk operation and
 * export exactly as it narrows the list. Same parity idea as `masivoFilterParity.test.jsx`.
 */
import { createElement } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { buildFilterQueryString, ingresoParams } from './exportFilterParams';
import CalcularWebModal from './CalcularWebModal';
import CalcularPVPModal from './CalcularPVPModal';
import api from '../services/api';

vi.mock('../services/api', () => ({
  default: { post: vi.fn().mockResolvedValue({ data: { procesados: 1 } }), get: vi.fn() },
}));

vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: () => true }),
}));

describe('ingresoParams', () => {
  it('is empty without a type', () => {
    expect(ingresoParams(null, 30)).toEqual({});
    expect(ingresoParams(undefined, undefined)).toEqual({});
  });

  it('sends the type, and the period only when it is not 7', () => {
    expect(ingresoParams('nuevos', 7)).toEqual({ ingreso: 'nuevos' });
    expect(ingresoParams('nuevos', undefined)).toEqual({ ingreso: 'nuevos' });
    expect(ingresoParams('reingresos', 90)).toEqual({ ingreso: 'reingresos', ingreso_dias: 90 });
  });
});

describe('buildFilterQueryString — Ingresos', () => {
  it('appends ingreso and ingreso_dias', () => {
    expect(buildFilterQueryString({ filtroIngreso: 'reingresos', ingresoDias: 30 })).toBe('&ingreso=reingresos&ingreso_dias=30');
  });

  it('omits ingreso_dias at 7 and everything without a type', () => {
    expect(buildFilterQueryString({ filtroIngreso: 'nuevos', ingresoDias: 7 })).toBe('&ingreso=nuevos');
    expect(buildFilterQueryString({ ingresoDias: 30 })).toBe('');
  });

  it('keeps the old ERP-creation filter', () => {
    expect(buildFilterQueryString({ filtroNuevos: 'ultimos_7_dias' })).toBe('&nuevos_ultimos_7_dias=true');
  });
});

// The bulk modals confirm in an in-app dialog.
async function runBulk(Modal, filtrosActivos) {
  render(createElement(Modal, { onClose: () => {}, onSuccess: () => {}, filtrosActivos, showToast: () => {} }));
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /calcular/i }));
  await user.click(await screen.findByRole('button', { name: 'Confirmar' }));
  return api.post.mock.calls.at(-1)[1].filtros;
}

describe('Bulk price calculations narrow by Ingresos', () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => vi.unstubAllGlobals());

  it.each([
    ['CalcularWebModal', CalcularWebModal],
    ['CalcularPVPModal', CalcularPVPModal],
  ])('%s sends ingreso + ingreso_dias, and still the old flag', async (_name, Modal) => {
    vi.stubGlobal('confirm', vi.fn(() => true));
    const filtros = await runBulk(Modal, {
      marcas: ['ACME'],
      filtroIngreso: 'reingresos',
      ingresoDias: 15,
      filtroNuevos: 'ultimos_7_dias',
    });
    expect(filtros).toMatchObject({ ingreso: 'reingresos', ingreso_dias: 15, nuevos_ultimos_7_dias: true });
  });
});
