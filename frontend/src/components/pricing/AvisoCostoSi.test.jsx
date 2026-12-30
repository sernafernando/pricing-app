import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

vi.mock('../../services/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true, permisos: [], loading: false }) }));

import api from '../../services/api';
import CalcularPVPModal from '../CalcularPVPModal';
import CalcularWebModal from '../CalcularWebModal';
import PricingModalTesla from '../PricingModalTesla';
import ListPriceCell from '../publicacionesMl/ListPriceCell';
import PriceEditCell from '../publicacionesMl/PriceEditCell';
import RecalcularCuotasModal from '../publicacionesMl/RecalcularCuotasModal';
import { CostosTpContext } from '../publicacionesMl/costosTp';

const PRODUCTO = { item_id: 4101, codigo: 'X', descripcion: 'Router', marca: 'TP-LINK', categoria: 'Redes', stock: 1, costo: 10, moneda_costo: 'USD' };
const AVISO = /s\/ Costo SI/;
const con = (costosTp, children) => render(<CostosTpContext.Provider value={costosTp}>{children}</CostosTpContext.Provider>);
const nada = () => {};

// What saves over the costo SI while the screen shows the Costo TP says so before it is confirmed.
const VENTANAS = [
  ['Recalcular cuotas', <RecalcularCuotasModal listaTipo="web" itemIds={[1]} onClose={nada} showToast={nada} />],
  ['Calcular Web Transf.', <CalcularWebModal itemIds={[1]} onClose={nada} onSuccess={nada} showToast={nada} />],
  ['Calcular PVP', <CalcularPVPModal itemIds={[1]} onClose={nada} onSuccess={nada} showToast={nada} />],
  ['the calculator', <PricingModalTesla isOpen producto={PRODUCTO} onClose={nada} onSave={nada} />],
];

beforeEach(() => {
  api.get.mockResolvedValue({ data: { con_oferta: 0, total_publicaciones: 0, publicaciones: [] } });
});

describe('what keeps saving over the costo SI', () => {
  it.each(VENTANAS)('%s says it with "Costos TP" on, and nothing with it off', async (_, ventana) => {
    const { unmount } = con(true, ventana);
    expect(await screen.findByText(AVISO)).toBeInTheDocument();
    unmount();
    con(false, ventana);
    expect(screen.queryByText(AVISO)).not.toBeInTheDocument();
  });

  it.each([true, false])('the price typed in the table (tick %s)', async (costosTp) => {
    con(costosTp, <PriceEditCell label="Precio Clásica" value={100} onSave={nada}>100</PriceEditCell>);
    expect(screen.queryByText(AVISO)).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole('button'));
    expect(screen.queryAllByText(AVISO)).toHaveLength(costosTp ? 1 : 0);
  });

  it.each([true, false])('the markup under a price of the table (tick %s)', (costosTp) => {
    const column = { price: 'precio', markup: 'markup', markupScale: 1 };
    con(costosTp, <ListPriceCell product={{ precio: 100, markup: 20 }} column={column} canSeeMargin />);
    expect(screen.queryAllByText(AVISO)).toHaveLength(costosTp ? 1 : 0);
  });
});
