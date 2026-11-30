import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { notificacionSuscripcionesAPI } from '../../services/api';
import SuscripcionesNotificaciones from './SuscripcionesNotificaciones';

vi.mock('../../services/api', () => ({
  default: {},
  notificacionSuscripcionesAPI: {
    mias: vi.fn(),
    cambiarMias: vi.fn(),
    deUsuario: vi.fn(),
    cambiarDeUsuario: vi.fn(),
  },
}));

const tipo = (over) => ({
  tipo: 'compras.factura_cargada',
  label: 'Factura cargada en un pedido de compra',
  familia: 'compras',
  por_defecto: true,
  override: null,
  recibe: true,
  ...over,
});

const datos = (puedeEditar, tipos = [tipo()]) => ({
  usuario_id: 7,
  usuario_nombre: 'Ana',
  puede_editar: puedeEditar,
  tipos,
});

beforeEach(() => {
  vi.clearAllMocks();
});

describe('SuscripcionesNotificaciones (own list)', () => {
  it('without a permission: read-only, the switch is disabled and nothing is sent', async () => {
    notificacionSuscripcionesAPI.mias.mockResolvedValue({ data: datos(false) });
    render(<SuscripcionesNotificaciones />);

    const toggle = await screen.findByRole('switch', { name: 'Recibe' });
    expect(toggle).toBeDisabled();
    expect(screen.getByText(/pedile a un administrador/)).toBeInTheDocument();
    await userEvent.click(toggle);
    expect(notificacionSuscripcionesAPI.cambiarMias).not.toHaveBeenCalled();
  });

  it('with gestionar_propias: a click mutes the tipo and shows the saved state', async () => {
    notificacionSuscripcionesAPI.mias.mockResolvedValue({ data: datos(true) });
    notificacionSuscripcionesAPI.cambiarMias.mockResolvedValue({
      data: { suscripciones: datos(true, [tipo({ override: false, recibe: false })]), marcadas_leidas: 2 },
    });
    render(<SuscripcionesNotificaciones titulo="Qué notificaciones recibís" />);

    await userEvent.click(await screen.findByRole('switch', { name: 'Recibe' }));

    expect(notificacionSuscripcionesAPI.cambiarMias).toHaveBeenCalledWith('compras.factura_cargada', false);
    const off = await screen.findByRole('switch', { name: 'No recibe' });
    expect(off).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByText('Silenciada a mano')).toBeInTheDocument();
  });

  it('groups tipos by family', async () => {
    notificacionSuscripcionesAPI.mias.mockResolvedValue({
      data: datos(false, [tipo(), tipo({ tipo: 'markup_bajo', label: 'Venta con markup bajo', familia: 'markup' })]),
    });
    render(<SuscripcionesNotificaciones />);

    const markup = await screen.findByRole('region', { name: 'Markup' });
    expect(within(markup).getByText('Venta con markup bajo')).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Compras' })).getByText(/Factura cargada/)).toBeInTheDocument();
  });

  it('speaks to the user about his own role', async () => {
    notificacionSuscripcionesAPI.mias.mockResolvedValue({
      data: datos(false, [tipo(), tipo({ tipo: 'markup_bajo', label: 'Markup', familia: 'markup', por_defecto: false, recibe: false }), tipo({ tipo: 'compras.faltantes', label: 'Faltantes', por_defecto: null, recibe: null })]),
    });
    render(<SuscripcionesNotificaciones />);

    expect(await screen.findByText('Por tu rol o permisos')).toBeInTheDocument();
    expect(screen.getByText('Tu rol no la recibe')).toBeInTheDocument();
    expect(screen.getByText('Solo cuando te toca (por ejemplo, el pedido a tu cargo)')).toBeInTheDocument();
  });

  it('a refused change says so', async () => {
    notificacionSuscripcionesAPI.mias.mockResolvedValue({ data: datos(true) });
    notificacionSuscripcionesAPI.cambiarMias.mockRejectedValue({ response: { status: 403 } });
    render(<SuscripcionesNotificaciones />);

    await userEvent.click(await screen.findByRole('switch', { name: 'Recibe' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('No tenés permiso para cambiar esto.');
  });
});

describe('SuscripcionesNotificaciones (another user)', () => {
  it('changes that user through the admin endpoint', async () => {
    notificacionSuscripcionesAPI.deUsuario.mockResolvedValue({ data: datos(true) });
    notificacionSuscripcionesAPI.cambiarDeUsuario.mockResolvedValue({
      data: { suscripciones: datos(true, [tipo({ override: false, recibe: false })]), marcadas_leidas: 0 },
    });
    render(<SuscripcionesNotificaciones usuarioId={7} titulo="Notificaciones que recibe" />);

    await userEvent.click(await screen.findByRole('switch', { name: 'Recibe' }));

    expect(notificacionSuscripcionesAPI.deUsuario).toHaveBeenCalledWith(7);
    expect(notificacionSuscripcionesAPI.cambiarDeUsuario).toHaveBeenCalledWith(7, 'compras.factura_cargada', false);
  });

  it('speaks about that user ("su"), never "tu"', async () => {
    notificacionSuscripcionesAPI.deUsuario.mockResolvedValue({
      data: datos(true, [tipo(), tipo({ tipo: 'markup_bajo', label: 'Markup', familia: 'markup', por_defecto: false, recibe: false }), tipo({ tipo: 'compras.faltantes', label: 'Faltantes', por_defecto: null, recibe: null })]),
    });
    render(<SuscripcionesNotificaciones usuarioId={7} titulo="Notificaciones que recibe" />);

    expect(await screen.findByText('Por su rol o permisos')).toBeInTheDocument();
    expect(screen.getByText('Su rol no la recibe')).toBeInTheDocument();
    expect(screen.getByText('Solo cuando le toca (por ejemplo, el pedido a su cargo)')).toBeInTheDocument();
    expect(screen.queryByText(/\btu\b/i)).not.toBeInTheDocument();
  });

  it('renders nothing when the viewer lacks notificaciones.gestionar (403)', async () => {
    notificacionSuscripcionesAPI.deUsuario.mockRejectedValue({ response: { status: 403 } });
    const { container } = render(<SuscripcionesNotificaciones usuarioId={7} titulo="Notificaciones que recibe" />);

    await vi.waitFor(() => expect(container).toBeEmptyDOMElement());
  });
});
