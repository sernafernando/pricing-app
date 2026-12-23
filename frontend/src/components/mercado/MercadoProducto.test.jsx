/**
 * The "Mercado" tab of a product (handoffs/nubimetrics-plan.md PR4): on demand, our product next to the market for the
 * same EAN or model, "Sin datos de mercado" on any failure, and a link to the Mercado screen with the same search.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MercadoProducto from './MercadoProducto';
import { modelosDelProducto } from './mercadoFormato';
import { nubimetricsAPI } from '../../services/api';
import { MERCADO_HEX_S } from './mercadoFixtures';

vi.mock('../../services/api', () => ({
  nubimetricsAPI: { mercado: vi.fn() },
}));

// The fixture's top model: E60IUGSHEXS2025, EANs 0691044647308 and 4752224009753.
const HEX_S = {
  ean: '4752224009753',
  modelo: 'E60iUGS',
  nombre: 'ROUTER MIKROTIK HEX S E60IUGS',
  marca: 'MIKROTIK',
  stock: 12,
  precioLista: 139900,
};

beforeEach(() => {
  vi.clearAllMocks();
  nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
});

const buscar = async (user) => user.click(screen.getByRole('button', { name: /buscar en el mercado/i }));

describe('modelosDelProducto', () => {
  const modelos = MERCADO_HEX_S.modelos;

  it('matches by EAN, ignoring leading zeros', () => {
    expect(modelosDelProducto(modelos, { ean: '691044647308' }).map((m) => m.modelo)).toEqual(['E60IUGSHEXS2025']);
  });

  it('matches by model ignoring case, spaces and dashes', () => {
    expect(modelosDelProducto(modelos, { modelo: 'e60iugs-hexs 2025' }).map((m) => m.modelo)).toEqual(['E60IUGSHEXS2025']);
  });

  it('finds nothing without an EAN or a model, or when neither matches', () => {
    expect(modelosDelProducto(modelos, {})).toEqual([]);
    expect(modelosDelProducto(modelos, { ean: '7790000000000', modelo: 'ZZ9' })).toEqual([]);
  });
});

describe('MercadoProducto', () => {
  it('asks nothing until "Buscar en el mercado", with the model and the brand as the search', async () => {
    const user = userEvent.setup();
    render(<MercadoProducto {...HEX_S} />);
    expect(screen.getByLabelText('Título')).toHaveValue('E60iUGS');
    expect(screen.getByLabelText('Marca')).toHaveValue('MIKROTIK');
    expect(nubimetricsAPI.mercado).not.toHaveBeenCalled();

    await buscar(user);
    expect(nubimetricsAPI.mercado).toHaveBeenCalledWith({ titulo: 'E60iUGS', marca: 'MIKROTIK' });
  });

  it('searches by the name when the product has no model', () => {
    render(<MercadoProducto {...HEX_S} modelo={null} />);
    expect(screen.getByLabelText('Título')).toHaveValue('ROUTER MIKROTIK HEX S E60IUGS');
  });

  it('shows our product next to the market for the same EAN, as approximate figures with their window', async () => {
    const user = userEvent.setup();
    render(<MercadoProducto {...HEX_S} modelo="otro" />);
    await buscar(user);

    const mercado = await screen.findByRole('region', { name: 'Este producto en el mercado' });
    expect(within(mercado).getByText('E60IUGSHEXS2025')).toBeInTheDocument();
    expect(within(mercado).getByText('$ 127.750 – $ 146.800')).toBeInTheDocument();
    expect(within(mercado).getByText('69,6')).toBeInTheDocument(); // 2,32 u. a day × 30
    const nuestro = screen.getByRole('region', { name: 'Nosotros' });
    expect(within(nuestro).getByText('12')).toBeInTheDocument();
    expect(within(nuestro).getByText('$ 139.900')).toBeInTheDocument();
    expect(screen.getByText(/Ventana 1\/11 – 8\/12 \(38 días\)/)).toBeInTheDocument();
    expect(within(mercado).getByText('Aprox.')).toBeInTheDocument();
  });

  it('says when no market model matches the EAN or the model, and shows the top ones', async () => {
    const user = userEvent.setup();
    render(<MercadoProducto {...HEX_S} ean="7790000000000" modelo="ZZ9" />);
    await buscar(user);

    expect(await screen.findByText(/Ningún modelo del mercado coincide con el EAN 7790000000000 ni el modelo ZZ9/)).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Este producto en el mercado' })).not.toBeInTheDocument();
    const tabla = screen.getByRole('table', { name: 'Modelos que más venden' });
    expect(within(tabla).getByText('E60IUGSHEXS2025')).toBeInTheDocument();
  });

  it('says "Sin datos de mercado" when the search brings no listings, never an empty table', async () => {
    nubimetricsAPI.mercado.mockResolvedValue({
      data: { ...MERCADO_HEX_S, total_publicaciones: 0, publicaciones: [], modelos: [] },
    });
    const user = userEvent.setup();
    render(<MercadoProducto {...HEX_S} />);
    await buscar(user);

    const sinDatos = await screen.findByRole('status');
    expect(sinDatos).toHaveTextContent('Sin datos de mercado');
    expect(sinDatos).toHaveTextContent('No hay publicaciones para el EAN 4752224009753 ni el modelo E60iUGS');
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByText(/Los que más venden/)).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Nosotros' })).not.toBeInTheDocument();
  });

  it.each([
    ['the integration is off', { status: 503, data: { error: { message: 'Nubimetrics está apagado (lo apagó un administrador); las búsquedas ya hechas siguen disponibles' } } }, 'Nubimetrics está apagado'],
    ['the user reached the cap', { status: 429, data: { error: { message: 'Llegaste a 10 búsquedas nuevas en Nubimetrics por usuario en esta hora' } } }, 'Llegaste a 10 búsquedas'],
    ['a validation list', { status: 422, data: { detail: [{ msg: 'String should have at least 2 characters' }] } }, 'at least 2 characters'],
    // The backend's two 502s: Nubimetrics failed, or it refused the company key (the integration was turned off).
    ['Nubimetrics failed (502)', { status: 502, data: { error: { message: 'Nubimetrics no pudo responder la consulta. Probá de nuevo más tarde; las búsquedas ya hechas siguen disponibles' } } }, 'Nubimetrics no pudo responder la consulta'],
    ['Nubimetrics refused the key (502)', { status: 502, data: { error: { message: 'Nubimetrics rechazó la clave de la empresa: se apagó la integración y se avisó a los administradores. Las búsquedas ya hechas siguen disponibles' } } }, 'rechazó la clave de la empresa'],
    ['a 502 from the proxy with no body', { status: 502, data: '<html>Bad Gateway</html>' }, 'Nubimetrics no respondió.'],
    ['no answer at all', undefined, 'Nubimetrics no respondió.'],
  ])('says "Sin datos de mercado" when %s', async (_caso, response, motivo) => {
    nubimetricsAPI.mercado.mockRejectedValue(Object.assign(new Error('x'), { response }));
    const user = userEvent.setup();
    render(<MercadoProducto {...HEX_S} />);
    await buscar(user);
    const sinDatos = await screen.findByRole('status');
    expect(sinDatos).toHaveTextContent('Sin datos de mercado');
    expect(sinDatos).toHaveTextContent(motivo);
  });

  it('refuses a title shorter than 2 letters without asking', async () => {
    const user = userEvent.setup();
    render(<MercadoProducto {...HEX_S} />);
    await user.clear(screen.getByLabelText('Título'));
    await user.type(screen.getByLabelText('Título'), ' x ');
    await buscar(user);
    expect(screen.getByRole('alert')).toHaveTextContent('al menos 2 letras');
    expect(nubimetricsAPI.mercado).not.toHaveBeenCalled();
  });

  it('links to the Mercado screen with the same search', async () => {
    const user = userEvent.setup();
    render(<MercadoProducto {...HEX_S} />);
    await user.clear(screen.getByLabelText('Título'));
    await user.type(screen.getByLabelText('Título'), 'hex s');
    expect(screen.getByRole('link', { name: /ver en mercado/i })).toHaveAttribute(
      'href',
      '/mercado?titulo=hex+s&marca=MIKROTIK',
    );
  });
});
