import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import api from '../../services/api';
import PlanesPorAprobar from './PlanesPorAprobar';

// The real api module, so the endpoint paths are part of the test (axios calls spied below).
vi.unmock('../../services/api');

const PLAN = {
  plan_id: 'p_primera',
  tool: 'clasica_primera_carga',
  usuario_id: 2,
  usuario_nombre: 'Usuario Demo',
  cliente: 'Claude',
  motivo: 'Primera carga del lote nuevo',
  created_at: '2026-12-22T12:00:00Z',
  expires_at: '2026-12-23T12:00:00Z',
  aprobado_por_id: null,
  aprobado_at: null,
  filas: [
    {
      objetivo: '9501',
      objetivo_label: 'P9501 - Notebook',
      accion: 'precio_primera_clasica',
      antes: { lista: 'web', precio: null },
      despues: { lista: 'web', precio: 150000, markup: 30, costo: 100000, sugerido_markup_total: 35, sugerido_precio: 171000 },
      estado: 'lista',
      detalle: null,
    },
    {
      objetivo: '9502',
      objetivo_label: 'P9502 - Mouse',
      accion: 'precio_primera_clasica',
      antes: {},
      despues: {},
      estado: 'bloqueada',
      detalle: 'ya_tiene_clasica: el producto ya tiene precio Clásica',
    },
  ],
};

const errorHttp = (status, message = 'x') =>
  Object.assign(new Error(`HTTP ${status}`), { response: { status, data: { error: { code: 'x', message } } } });

beforeEach(() => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: { items: [PLAN] } });
  vi.spyOn(api, 'post').mockResolvedValue({ data: { ...PLAN, aprobado_por_id: 1 } });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('PlanesPorAprobar', () => {
  it('lists each product with its proposed Clásica, markup and resulting Sugerido', async () => {
    render(<PlanesPorAprobar />);
    const fila = (await screen.findByText('P9501 - Notebook')).closest('tr');
    expect(api.get).toHaveBeenCalledWith('/admin/mcp/acciones', { params: { estado: 'por_aprobar' } });
    expect(within(fila).getByText('$ 100.000')).toBeInTheDocument();
    expect(within(fila).getByText('$ 150.000')).toBeInTheDocument();
    expect(within(fila).getByText('30%')).toBeInTheDocument();
    expect(within(fila).getByText('$ 171.000')).toBeInTheDocument();
    expect(within(fila).getByText('Se carga')).toBeInTheDocument();
    const bloqueada = screen.getByText('P9502 - Mouse').closest('tr');
    expect(within(bloqueada).getByText('No se carga')).toBeInTheDocument();
    expect(within(bloqueada).getByText(/ya_tiene_clasica/)).toBeInTheDocument();
    expect(screen.getByText('Primera carga del lote nuevo')).toBeInTheDocument();
  });

  it('approves the plan and tells who can apply it now', async () => {
    render(<PlanesPorAprobar />);
    await userEvent.click(await screen.findByRole('button', { name: 'Aprobar' }));
    expect(api.post).toHaveBeenCalledWith('/admin/mcp/planes/p_primera/aprobar');
    expect(await screen.findByRole('status')).toHaveTextContent('Avisale a Usuario Demo que ya lo puede aplicar');
    expect(screen.queryByText('P9501 - Notebook')).not.toBeInTheDocument();
  });

  it('shows one line per product when the order also sets its Sugerido', async () => {
    const [clasica] = PLAN.filas;
    const sugerido = { ...clasica, accion: 'tienda_sugerido', despues: { precio: 171000, markup_total: 37 } };
    api.get.mockResolvedValue({
      data: { items: [{ ...PLAN, tool: 'tienda_sugerido_cambiar', filas: [clasica, sugerido] }] },
    });
    render(<PlanesPorAprobar />);
    expect(await screen.findByText('Cambiar Sugerido (Tienda)')).toBeInTheDocument();
    expect(screen.getAllByText(clasica.objetivo_label)).toHaveLength(1);
  });

  it('shows the server reason when the approval is refused', async () => {
    api.post.mockRejectedValueOnce(errorHttp(409, 'el plan venció: que la persona genere uno nuevo'));
    render(<PlanesPorAprobar />);
    await userEvent.click(await screen.findByRole('button', { name: 'Aprobar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('el plan venció');
    expect(screen.getByText('P9501 - Notebook')).toBeInTheDocument();
  });

  it('renders nothing without the approval permission (403)', async () => {
    api.get.mockRejectedValueOnce(errorHttp(403));
    const { container } = render(<PlanesPorAprobar />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing when no plan waits', async () => {
    api.get.mockResolvedValueOnce({ data: { items: [] } });
    const { container } = render(<PlanesPorAprobar />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
