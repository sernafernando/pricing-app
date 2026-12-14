import { describe, it, expect } from 'vitest';
import { buscarEnMenu, normalizar } from './buscarMenu';

const SECCIONES = [
  { id: 'operaciones', title: 'Operaciones', items: [{ label: 'Preparación', path: '/pedidos-preparacion' }, { label: 'Mi día', path: '/crm/mi-dia' }] },
  { id: 'reportes', title: 'Reportes', items: [{ label: 'Métricas', path: '/metricas-ml' }, { label: 'Cálculos', path: '/calculos' }] },
  { id: 'rrhh', title: 'RRHH', items: [{ label: 'Sueldos', path: '/rrhh/sueldos' }] },
];
const CLAVES = { '/crm/mi-dia': ['actividad', 'visitas'], '/rrhh/sueldos': ['liquidación'] };
const rutas = (q, claves = CLAVES) => buscarEnMenu(SECCIONES, q, claves).map((r) => r.item.path);

describe('buscarEnMenu', () => {
  it('ignores accents and case', () => {
    expect(normalizar('PreparaCIÓN')).toBe('preparacion');
    expect(rutas('metricas')).toEqual(['/metricas-ml']);
    expect(rutas('CÁLC')).toEqual(['/calculos']);
  });

  it('matches by section and keeps the section with each result', () => {
    expect(rutas('rrhh')).toEqual(['/rrhh/sueldos']);
    expect(buscarEnMenu(SECCIONES, 'sueldos', CLAVES)[0].seccion.title).toBe('RRHH');
  });

  it('matches the keywords of an item', () => {
    expect(rutas('visitas')).toEqual(['/crm/mi-dia']);
    expect(rutas('liquidacion')).toEqual(['/rrhh/sueldos']);
  });

  it('every word must match somewhere', () => {
    expect(rutas('operaciones dia')).toEqual(['/crm/mi-dia']);
    expect(rutas('operaciones sueldos')).toEqual([]);
  });

  it('a label that starts with the text comes first, then labels that contain it, then section or keyword matches', () => {
    // "Cálculos" starts with "ca", "Métricas" contains it; menu order would put Métricas first.
    expect(rutas('ca')).toEqual(['/calculos', '/metricas-ml']);
  });

  it('an empty query gives no results', () => {
    expect(rutas('')).toEqual([]);
    expect(rutas('   ')).toEqual([]);
  });
});
