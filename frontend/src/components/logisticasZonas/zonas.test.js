import { describe, expect, it } from 'vitest';
import { agruparZonas, buscarEnZonas, estadoZona } from './zonas';

const cp = (codigo_postal, barrio, cordon, cantidad_envios = 1) => ({ codigo_postal, barrio, localidad: barrio, cordon, cantidad_envios });
const CPS = [
  cp('1082', 'Balvanera', 'CABA', 5),
  cp('1083', 'BALVANERA', 'CABA', 2),
  cp('1084', 'Balvanera', 'CABA', 3),
  cp('1766', 'Tapiales', 'Cordón 1'),
  cp('1770', 'Tapiales', 'Cordón 2'),
  cp('1814', 'Cañuelas', 'Cordón 3'),
  cp('1600', null, 'Cordón 1'),
  cp('9999', 'Bariloche', null),
];
const resumen = (cordones) => cordones.map((c) => [c.nombre, c.barrios.map((b) => `${b.nombre} ${b.cps.length}`)]);

describe('zonas', () => {
  it('groups by cordón and then by barrio: without cordón first, "Sin barrio" last, never one barrio across two cordones', () => {
    const cordones = agruparZonas(CPS);
    expect(resumen(cordones)).toEqual([
      ['Sin asignar', ['Bariloche 1']],
      ['CABA', ['Balvanera 3']],
      ['Cordón 1', ['Tapiales 1', 'Sin barrio 1']],
      ['Cordón 2', ['Tapiales 1']],
      ['Cordón 3', ['Cañuelas 1']],
    ]);
    expect(cordones[1].envios).toBe(10);
  });

  it('a cordón written some other way is in sight too, never dropped', () => {
    const cordones = agruparZonas([cp('1900', 'La Plata', 'Cordón 4'), cp('1082', 'Balvanera', 'CABA')]);
    expect(resumen(cordones)).toEqual([['CABA', ['Balvanera 1']], ['Cordón 4', ['La Plata 1']]]);
  });

  it('a search finds a CP or a barrio without accents, and the group still knows all of its postal codes', () => {
    const [caba] = buscarEnZonas(agruparZonas(CPS), '1083');
    expect(caba.visibles[0].visibles.map((c) => c.codigo_postal)).toEqual(['1083']);
    expect(caba.visibles[0].cps).toHaveLength(3);
    expect(buscarEnZonas(agruparZonas(CPS), 'canuelas').map((c) => c.nombre)).toEqual(['Cordón 3']);
    expect(buscarEnZonas(agruparZonas(CPS), 'nada')).toEqual([]);
  });

  it('all, some or none', () => {
    const cps = CPS.slice(0, 2);
    expect(estadoZona(cps, new Set())).toBe('todo');
    expect(estadoZona(cps, new Set(['1082']))).toBe('parte');
    expect(estadoZona(cps, new Set(['1082', '1083']))).toBe('nada');
  });
});
