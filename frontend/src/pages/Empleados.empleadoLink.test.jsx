import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { rrhhAPI } from '../services/api';
import Empleados from './Empleados';

// `/rrhh/empleados?empleado=<empleado id>` (the internal id, not the legajo number): a link from elsewhere in Pricing
// (a vendedor's name) opens that employee's ficha.

vi.mock('../services/api', () => {
  const lista = (data) => vi.fn().mockResolvedValue({ data });
  return {
    rrhhAPI: {
      listarEmpleados: lista({ items: [], total: 0 }),
      contadoresEmpleados: lista({ activos: 0, licencia: 0, bajas: 0 }),
      obtenerFiltrosEmpleados: lista({ areas: [], puestos: [] }),
      listarMotivosBaja: lista([]),
      listarTiposDocumento: lista([]),
      listarHorarios: lista([]),
      listarHorariosEmpleado: lista([]),
      listarDocumentos: lista([]),
      obtenerEmpleado: vi.fn(),
    },
    empresasAPI: { listar: lista([]) },
  };
});
const permisos = vi.hoisted(() => ({ gestionar: true }));
vi.mock('../contexts/PermisosContext', () => ({
  usePermisos: () => ({ tienePermiso: (c) => c !== 'rrhh.gestionar' || permisos.gestionar, cargandoPermisos: false }),
}));
vi.mock('react-leaflet', () => ({ MapContainer: () => null, TileLayer: () => null, Marker: () => null, Popup: () => null }));

const EMPLEADO = { id: 9, legajo: '0012', nombre: 'Ana', apellido: 'Pérez', dni: '31222333', estado: 'activo' };

function Direccion() {
  const { search } = useLocation();
  return <output aria-label="search">{search}</output>;
}

const renderEn = (url) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/rrhh/empleados" element={<><Empleados /><Direccion /></>} />
      </Routes>
    </MemoryRouter>,
  );

describe('Empleados: ?empleado= deep link', () => {
  beforeEach(() => {
    permisos.gestionar = true;
    rrhhAPI.obtenerEmpleado.mockReset().mockResolvedValue({ data: EMPLEADO });
  });

  it("opens that legajo's ficha and leaves the address clean", async () => {
    renderEn('/rrhh/empleados?empleado=9');

    expect(await screen.findByRole('heading', { name: 'Editar Empleado' })).toBeInTheDocument();
    expect(rrhhAPI.obtenerEmpleado).toHaveBeenCalledWith(9);
    expect(screen.getByDisplayValue('Pérez')).toBeInTheDocument();
    expect(screen.getByLabelText('search')).toHaveTextContent(/^$/);
  });

  it('an unknown employee says so and opens nothing', async () => {
    rrhhAPI.obtenerEmpleado.mockRejectedValue({ response: { status: 404, data: { detail: 'Empleado no encontrado' } } });
    renderEn('/rrhh/empleados?empleado=999');

    expect(await screen.findByText('Empleado no encontrado')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Editar Empleado' })).not.toBeInTheDocument();
  });

  it('without rrhh.gestionar it does not open the editable ficha and says why', async () => {
    permisos.gestionar = false;
    renderEn('/rrhh/empleados?empleado=9');

    expect(await screen.findByRole('alert')).toHaveTextContent('Para abrir la ficha hace falta el permiso para gestionar empleados');
    expect(rrhhAPI.obtenerEmpleado).not.toHaveBeenCalled();
    expect(screen.queryByRole('heading', { name: 'Editar Empleado' })).not.toBeInTheDocument();
  });

  it('a non-numeric value is ignored', async () => {
    renderEn('/rrhh/empleados?empleado=abc');
    await screen.findByLabelText('search');
    expect(rrhhAPI.obtenerEmpleado).not.toHaveBeenCalled();
  });
});
