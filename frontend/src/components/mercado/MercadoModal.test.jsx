/**
 * The market of one product in a modal (handoffs/nubimetrics-plan.md PR4, Publicaciones ML rows and Tienda): with
 * access to the product's ficha it reads the master (EAN and model), otherwise it uses the row's own data; on demand.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import MercadoModal from './MercadoModal';
import { nubimetricsAPI, productoMaestroAPI } from '../../services/api';
import { MERCADO_HEX_S } from './mercadoFixtures';

vi.mock('../../services/api', () => ({
  nubimetricsAPI: { mercado: vi.fn() },
  productoMaestroAPI: { leer: vi.fn() },
}));

const MAESTRO = {
  codigo: '4752224009753',
  campos: {
    ean: { valor: '4752224009753' },
    codigo_fabricante: { valor: 'E60iUGS' },
    nombre: { valor: 'ROUTER MIKROTIK HEX S E60IUGS' },
    marca_id: { valor: 7, nombre: 'MIKROTIK' },
  },
  lectura: { stock: 12, precio_lista_ml: 139900 },
};

// What a row knows without the ficha: its code (often the EAN with a suffix), name, brand, stock and list price.
const FILA = { ean: '4752224009753-WH', nombre: 'ROUTER HEX S BLANCO', marca: 'MIKROTIK', stock: 3, precioLista: 150000 };

beforeEach(() => {
  vi.clearAllMocks();
  productoMaestroAPI.leer.mockResolvedValue({ data: MAESTRO });
});

describe('MercadoModal', () => {
  it("reads the product's master for its model and brand, and asks Nubimetrics nothing until Buscar", async () => {
    render(<MercadoModal itemId={5} producto={FILA} leerMaestro onClose={() => {}} />);

    expect(await screen.findByLabelText('Título')).toHaveValue('E60iUGS');
    expect(screen.getByLabelText('Marca')).toHaveValue('MIKROTIK');
    expect(productoMaestroAPI.leer).toHaveBeenCalledWith(5);
    expect(screen.getByRole('heading', { name: /Mercado · ROUTER MIKROTIK HEX S E60IUGS/ })).toBeInTheDocument();
    expect(nubimetricsAPI.mercado).not.toHaveBeenCalled();

    // Our stock and price come from the master too, next to the market once it is asked.
    nubimetricsAPI.mercado.mockResolvedValue({ data: MERCADO_HEX_S });
    await userEvent.setup().click(screen.getByRole('button', { name: /buscar en el mercado/i }));
    const nosotros = await screen.findByRole('region', { name: 'Nosotros' });
    expect(nosotros).toHaveTextContent('12');
    expect(nosotros).toHaveTextContent('139.900');
  });

  it("without access to the ficha it uses the row's data and never reads the master", async () => {
    render(<MercadoModal itemId={5} producto={FILA} onClose={() => {}} />);

    expect(await screen.findByLabelText('Título')).toHaveValue('ROUTER HEX S BLANCO');
    expect(screen.getByLabelText('Marca')).toHaveValue('MIKROTIK');
    expect(screen.getByRole('heading', { name: /Mercado · ROUTER HEX S BLANCO/ })).toBeInTheDocument();
    expect(productoMaestroAPI.leer).not.toHaveBeenCalled();
  });

  it("falls back to the row's data when the master cannot be read", async () => {
    productoMaestroAPI.leer.mockRejectedValue({ response: { status: 403 } });
    render(<MercadoModal itemId={5} producto={FILA} leerMaestro onClose={() => {}} />);

    expect(await screen.findByLabelText('Título')).toHaveValue('ROUTER HEX S BLANCO');
  });

  it('closes with its close button', async () => {
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<MercadoModal itemId={5} producto={FILA} onClose={onClose} />);

    await user.click(await screen.findByRole('button', { name: /cerrar/i }));
    expect(onClose).toHaveBeenCalled();
  });
});
