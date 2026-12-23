import { describe, it, expect } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { useTiendaFilters, TIENDA_PRESET_PARAMS, normalizeTiendaPresetParams } from './useTiendaFilters';

function wrapperWithURL(initialEntries = ['/']) {
  return function URLWrapper({ children }) {
    return <MemoryRouter initialEntries={initialEntries}>{children}</MemoryRouter>;
  };
}

const useFiltersWithLocation = () => {
  const filters = useTiendaFilters();
  const location = useLocation();
  return { filters, search: location.search };
};

describe('useTiendaFilters — Ingresos (nuevos ingresos / reingresos) filter', () => {
  it('defaults to no filter and a 7-day period, and sends nothing', () => {
    const { result } = renderHook(() => useTiendaFilters(), { wrapper: wrapperWithURL() });
    expect(result.current.filtroIngreso).toBeNull();
    expect(result.current.ingresoDias).toBe(7);
    const params = result.current.construirFiltrosParams();
    expect(params.ingreso).toBeUndefined();
    expect(params.ingreso_dias).toBeUndefined();
  });

  it('sends ingreso, and ingreso_dias only when the period is not 7', () => {
    const { result } = renderHook(() => useTiendaFilters(), { wrapper: wrapperWithURL() });
    act(() => result.current.setFiltroIngreso('nuevos'));
    expect(result.current.construirFiltrosParams().ingreso).toBe('nuevos');
    expect(result.current.construirFiltrosParams().ingreso_dias).toBeUndefined();

    act(() => result.current.setIngresoDias(90));
    expect(result.current.construirFiltrosParams()).toMatchObject({ ingreso: 'nuevos', ingreso_dias: 90 });
  });

  it('writes ingreso / ingreso_dias to the URL and reads them back', () => {
    const { result } = renderHook(useFiltersWithLocation, { wrapper: wrapperWithURL() });
    act(() => {
      result.current.filters.setFiltroIngreso('reingresos');
      result.current.filters.setIngresoDias(30);
    });
    const url = new URLSearchParams(result.current.search);
    expect(url.get('ingreso')).toBe('reingresos');
    expect(url.get('ingreso_dias')).toBe('30');

    const { result: reloaded } = renderHook(() => useTiendaFilters(), {
      wrapper: wrapperWithURL([`/${result.current.search}`]),
    });
    expect(reloaded.current.filtroIngreso).toBe('reingresos');
    expect(reloaded.current.ingresoDias).toBe(30);
  });

  it('omits ingreso_dias from the URL at the default 7', () => {
    const { result } = renderHook(useFiltersWithLocation, { wrapper: wrapperWithURL() });
    act(() => result.current.filters.setFiltroIngreso('nuevos'));
    expect(new URLSearchParams(result.current.search).has('ingreso_dias')).toBe(false);
  });

  it('Limpiar clears the type and puts the period back to 7', () => {
    const { result } = renderHook(() => useTiendaFilters(), { wrapper: wrapperWithURL(['/?ingreso=nuevos&ingreso_dias=60']) });
    expect(result.current.filtroIngreso).toBe('nuevos');
    act(() => result.current.limpiarTodosFiltros());
    expect(result.current.filtroIngreso).toBeNull();
    expect(result.current.ingresoDias).toBe(7);
    expect(result.current.construirFiltrosParams().ingreso).toBeUndefined();
  });

  it('a preset of the new view carries it', () => {
    expect(TIENDA_PRESET_PARAMS).toEqual(expect.arrayContaining(['ingreso', 'ingreso_dias']));
    expect(normalizeTiendaPresetParams({ ingreso: 'reingresos', ingreso_dias: 15 })).toEqual({
      ingreso: 'reingresos',
      ingreso_dias: '15',
    });

    const { result } = renderHook(() => useTiendaFilters(), { wrapper: wrapperWithURL() });
    act(() => result.current.aplicarParams({ ingreso: 'reingresos', ingreso_dias: '15' }));
    expect(result.current.filtroIngreso).toBe('reingresos');
    expect(result.current.ingresoDias).toBe(15);
  });

  it('keeps the old ERP-creation filter working beside it', () => {
    const { result } = renderHook(() => useTiendaFilters(), { wrapper: wrapperWithURL(['/?nuevos=ultimos_7_dias']) });
    act(() => result.current.setFiltroIngreso('nuevos'));
    expect(result.current.construirFiltrosParams()).toMatchObject({ nuevos_ultimos_7_dias: true, ingreso: 'nuevos' });
  });
});
