/**
 * Config Operaciones → Tabs con PIN lists the Preparación tabs (Etiquetas ML included) even when the Preparación page,
 * which is lazy-loaded, was never opened in this session.
 */

import { describe, it, expect } from 'vitest';
import { getPaginas } from '../registry/tabRegistry';
import './ConfigOperaciones';

describe('Tabs con PIN catalog', () => {
  it('has every Preparación tab without loading the Preparación page', () => {
    const preparacion = getPaginas().find((p) => p.pagePath === '/pedidos-preparacion');
    expect(preparacion?.pageLabel).toBe('Preparación');
    expect(preparacion.tabs.map((t) => t.tabKey)).toEqual([
      'preparacion',
      'export',
      'codigos-postales',
      'envios-flex',
      'checkeo-colecta',
      'pistoleado',
      'etiquetas-ml',
    ]);
    expect(preparacion.tabs.find((t) => t.tabKey === 'etiquetas-ml').label).toBe('Etiquetas ML');
  });
});
