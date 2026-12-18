/** The Bonos panel shows the "monto a cobrar" table for a cost bonus only (owner 18/12, S1-S3). */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { productosAPI } from '../../services/api';
import { sellInBonosAPI } from '../../services/sellInAPI';
import { ALCANCE_VACIO, BONO } from './sellInFixtures';
import SellInBonoPanel from './SellInBonoPanel';

vi.mock('../../services/sellInAPI', () => ({
  sellInBonosAPI: { detalle: vi.fn(), alcance: vi.fn(), crear: vi.fn(), editar: vi.fn(), anular: vi.fn() },
  sellInAPI: { operaciones: vi.fn(), operacionProductos: vi.fn() },
}));
vi.mock('../../services/api', () => ({ productosAPI: { categorias: vi.fn(), listar: vi.fn() } }));

const part = (usd, ars) => ({
  by_currency: usd ? [{ currency: 'USD', ...usd }] : [],
  ars: ars ?? { units: 0, purchased: '0.00', owed: '0.00' },
});

// Bono 98 TP-LINK 3.6 %: invoices USD 858,674.40 -> 30,912.28; one credit note; stock on hand apart.
const AMOUNT_OWED = {
  invoices: part(
    { units: 26330, purchased: '858674.40', owed: '30912.28' },
    { units: 26330, purchased: '1030409280.00', owed: '37094734.08' },
  ),
  credit_notes: part(
    { units: 100, purchased: '20000.00', owed: '720.00' },
    { units: 100, purchased: '24000000.00', owed: '864000.00' },
  ),
  net: part(
    { units: 26230, purchased: '838674.40', owed: '30192.28' },
    { units: 26230, purchased: '1006409280.00', owed: '36230734.08' },
  ),
  stock_on_hand: part(
    { units: 21156, purchased: '746653.83', owed: '26879.54' },
    { units: 21156, purchased: '895984596.00', owed: '32255445.46' },
  ),
};

const COST_BONO = {
  ...BONO,
  id: 98,
  porcentaje: '3.6000',
  tipo: 'porcentaje',
  monto_unit: null,
  base: 'costo_venta',
  moneda_generado: 'USD',
  montos_generados: [{ moneda: 'USD', monto: '11648.08' }],
  monto_generado: '11648.08',
  unidades: 11954,
  compras_activas: 0,
};

beforeEach(() => {
  vi.clearAllMocks();
  sellInBonosAPI.alcance.mockResolvedValue({ data: ALCANCE_VACIO });
  productosAPI.categorias.mockResolvedValue({ data: { categorias: [] } });
  productosAPI.listar.mockResolvedValue({ data: { productos: [], total: 0, page: 1, page_size: 10 } });
});

const renderPanel = () =>
  render(<SellInBonoPanel bonoId={98} marcas={['TP-LINK']} puedeGestionar onSaved={vi.fn()} onClose={vi.fn()} onVerCompra={vi.fn()} />);

describe('SellInBonoPanel — monto a cobrar', () => {
  it('puts the amount owed first, and labels costo SI\'s discount as its effect, period and stock apart', async () => {
    // Owner 18/12: "47.486 u en facturas · $ 0,00 y USD 57.791,82 descontados del costo SI ... está mal hecho".
    sellInBonosAPI.detalle.mockResolvedValue({
      data: { ...COST_BONO, montos_generados: [{ moneda: 'ARS', monto: '0.00' }, { moneda: 'USD', monto: '57791.82' }], amount_owed: AMOUNT_OWED },
    });
    renderPanel();
    const seccion = await screen.findByRole('region', { name: 'Monto a cobrar' });
    const definicion = screen.getByRole('heading', { name: /Definición/ });
    // The headline comes before the definition.
    expect(seccion.compareDocumentPosition(definicion) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText('Facturas del período')).toBeInTheDocument();
    expect(screen.getByText('A cobrar')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Efecto en el costo SI (no es lo que nos deben): USD 30.912,28 de facturas del período · USD 26.879,54 del stock al inicio',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/u en facturas/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\$ 0,00/)).not.toBeInTheDocument();
  });

  it('describes a cost bonus as a sell in over the period\'s purchase invoices, not over sales', async () => {
    sellInBonosAPI.detalle.mockResolvedValue({ data: { ...COST_BONO, amount_owed: AMOUNT_OWED } });
    renderPanel();
    expect(await screen.findByText(/Se aplica a las facturas de compra de la marca con fecha dentro del período\./)).toBeInTheDocument();
    expect(screen.getByText(/El proveedor paga el porcentaje del total comprado, neto de notas de crédito\./)).toBeInTheDocument();
    expect(screen.getByText(/El stock en depósito al inicio se muestra aparte y no se cobra\./)).toBeInTheDocument();
    expect(screen.queryByText(/sin vincular compras ni facturas/)).not.toBeInTheDocument();
  });

  it('shows nothing for a bonus without amount_owed (purchases kind)', async () => {
    sellInBonosAPI.detalle.mockResolvedValue({ data: { ...BONO, base: 'factura' } });
    renderPanel();
    expect(await screen.findByText(/compras ·/)).toBeInTheDocument();
    expect(screen.queryByText('Facturas del período')).not.toBeInTheDocument();
  });
});
