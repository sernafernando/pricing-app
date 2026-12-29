import { expect, it } from 'vitest';
import { enlaceDeNotificacion, familiaDeTipo, tituloDeTipo } from './notificacionFamilias';

it('the notices of the new purchases open the order, or Depósito', () => {
  const missing = { tipo: 'compras.nuevas_faltantes', item_id: 25 };
  const resolved = { tipo: 'compras.nuevas_faltantes_resuelto', item_id: 25 };
  expect(tituloDeTipo(missing.tipo)).toBe('Faltantes en recepción');
  expect(tituloDeTipo(resolved.tipo)).toBe('Faltantes resueltos');
  expect(familiaDeTipo(missing.tipo)).toBe('compras');
  expect(enlaceDeNotificacion(missing)).toBe('/administracion/compras-nuevas?pedido=25');
  expect(enlaceDeNotificacion(resolved)).toBe('/administracion/compras-nuevas?tab=deposito');
});
