/**
 * metricas-fuera-ranking-marcas S2 (Daniela D1 "Acceso: opción «Ver ranking» en Clientes o Ventas. No se muestra por
 * defecto en el tablero"): the Clientes screen links to the por fuera customers ranking, only for a user who can open
 * Métricas por fuera.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../services/api';
import Clientes from './Clientes';

vi.mock('../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
const perms = vi.hoisted(() => ({ granted: [] }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (code) => perms.granted.includes(code) }),
}));

const RESPUESTAS = {
  '/clientes/campos-disponibles': { campos: [] },
};

beforeEach(() => {
  perms.granted = [];
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (RESPUESTAS[url]) return Promise.resolve({ data: RESPUESTAS[url] });
    if (url.startsWith('/clientes?')) return Promise.resolve({ data: { clientes: [], total: 0, total_pages: 0 } });
    return Promise.resolve({ data: [] });
  });
});

const renderClientes = () =>
  render(
    <MemoryRouter>
      <Clientes />
    </MemoryRouter>,
  );

describe('Clientes: "Ver ranking"', () => {
  it('links to the por fuera customers ranking for a user who can open Métricas por fuera', async () => {
    perms.granted = ['clientes.ver', 'ventas_fuera.ver_metricas_pdf'];
    renderClientes();
    const link = await screen.findByRole('link', { name: 'Ver ranking' });
    expect(link).toHaveAttribute('href', '/metricas-ml?canal=fuera&resumen=clientes');
  });

  it('is not offered without the por fuera metrics permission', async () => {
    perms.granted = ['clientes.ver', 'ml_metricas.ver'];
    renderClientes();
    await screen.findByRole('heading', { name: 'Clientes' });
    expect(screen.queryByRole('link', { name: 'Ver ranking' })).toBeNull();
  });
});
