/**
 * Preparación tabs and the operator PIN: Etiquetas ML goes through OperadorPinLock like Envíos Flex and Pistoleado,
 * so a PIN assigned in Config Operaciones → Tabs con PIN is asked for.
 */

import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import PedidosPreparacion from './PedidosPreparacion';

vi.mock('../services/api', () => ({ default: { get: vi.fn(() => Promise.resolve({ data: [] })), post: vi.fn() } }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (p) => p === 'preparacion.etiquetas_ml' }),
}));
vi.mock('../hooks/useOperador', () => ({ default: () => ({ operadorActivo: null }) }));
vi.mock('../hooks/usePrearmadasStats', () => ({ usePrearmadasStats: () => ({ statsById: {} }) }));
vi.mock('../components/TabEtiquetasML', () => ({ default: () => <div>contenido etiquetas</div> }));
vi.mock('../components/OperadorPinLock', () => ({
  default: ({ tabKey, pagePath, children }) => (
    <div data-testid="pin-lock" data-tab={tabKey} data-page={pagePath}>
      {children}
    </div>
  ),
}));

describe('PedidosPreparacion PIN', () => {
  it('locks the Etiquetas ML tab with the operator PIN of its page', async () => {
    render(<PedidosPreparacion />);
    const contenido = await screen.findByText('contenido etiquetas');
    const lock = contenido.closest('[data-testid="pin-lock"]');
    expect(lock).not.toBeNull();
    expect(lock).toHaveAttribute('data-tab', 'etiquetas-ml');
    expect(lock).toHaveAttribute('data-page', '/pedidos-preparacion');
  });
});
