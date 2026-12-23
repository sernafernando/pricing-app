import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import api from '../../services/api';
import VendedorLegajo from './VendedorLegajo';
import { olvidarLegajos } from './legajosPorVendedor';

// A vendedor's name links to their legajo (/rrhh/empleados?empleado=<id>), through #2555's vendedor → legajo map
// (GET /rrhh/unificacion/opciones). Only with rrhh.gestionar, which the ficha needs. Demo data.

vi.mock('../../services/api', () => ({ default: { get: vi.fn() } }));
const permisos = vi.hoisted(() => ({ codigos: ['rrhh.gestionar'] }));
vi.mock('../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (c) => permisos.codigos.includes(c) }),
}));

const OPCIONES = {
  vendedores: [
    { sm_id: 11, nombre: 'GOMEZ JUAN', legajo: { empleado_id: 4, legajo: '0004', nombre: 'Gómez, Juan' } },
    { sm_id: 14, nombre: 'FERNANDEZ PABLO' },
  ],
  whatsapp: [],
  anura: [],
};

const renderNombre = (smId, nombre) =>
  render(
    <MemoryRouter>
      <VendedorLegajo smId={smId}>{nombre}</VendedorLegajo>
    </MemoryRouter>,
  );

describe('VendedorLegajo', () => {
  beforeEach(() => {
    olvidarLegajos();
    permisos.codigos = ['rrhh.gestionar'];
    api.get.mockReset().mockResolvedValue({ data: OPCIONES });
  });

  it("links a vendedor with a legajo to that employee's ficha", async () => {
    renderNombre(11, 'GOMEZ JUAN');
    const link = await screen.findByRole('link', { name: 'GOMEZ JUAN' });
    expect(link).toHaveAttribute('href', '/rrhh/empleados?empleado=4');
    expect(link).toHaveAttribute('title', 'Ver legajo 0004 Gómez, Juan');
    expect(api.get).toHaveBeenCalledWith('/rrhh/unificacion/opciones');
  });

  it('a vendedor without legajo, or no vendedor, stays plain text', async () => {
    renderNombre(14, 'FERNANDEZ PABLO');
    renderNombre(null, 'Sin asignar');
    expect(await screen.findByText('FERNANDEZ PABLO')).toBeInTheDocument();
    expect(screen.getByText('Sin asignar')).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('the map is read once for every name on the page', async () => {
    renderNombre(11, 'GOMEZ JUAN');
    renderNombre(11, 'GOMEZ JUAN');
    expect(await screen.findAllByRole('link', { name: 'GOMEZ JUAN' })).toHaveLength(2);
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('without rrhh.gestionar nothing is read and the name is plain text', () => {
    permisos.codigos = ['rrhh.ver'];
    renderNombre(11, 'GOMEZ JUAN');
    expect(screen.getByText('GOMEZ JUAN')).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(api.get).not.toHaveBeenCalled();
  });

  it('a failed read leaves the name as plain text', async () => {
    api.get.mockRejectedValue({ response: { status: 503 } });
    renderNombre(11, 'GOMEZ JUAN');
    expect(await screen.findByText('GOMEZ JUAN')).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });
});
