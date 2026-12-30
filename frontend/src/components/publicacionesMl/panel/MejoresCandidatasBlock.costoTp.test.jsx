/** "Candidatas mejores" with "Costos TP" on: figures over the Costo TP, picked with the limits of always. */
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MejoresCandidatasBlock from './MejoresCandidatasBlock';
import { CostosTpContext } from '../costosTp';
import { promocionesAPI } from '../../../services/api';

vi.mock('../../../services/api', () => ({
  promocionesAPI: {
    getMarkupParaPrecio: vi.fn(),
    getPromocionesItem: vi.fn(),
    descartarHayMejores: vi.fn(),
    postPromocionItem: vi.fn(),
    getHayMejoresCriterios: vi.fn(),
    getCompetenciaCatalogo: vi.fn(),
  },
}));
vi.mock('../../../contexts/PermisosContext', () => ({
  usePermisos: () => ({ permisos: [], tienePermiso: () => true, cargandoPermisos: false }),
}));

const candidata = (markup) => ({
  status: 'candidate', promotion_type: 'SMART', promotion_id: 'P1', price: 900, nuestro_markup: markup, name: 'Potencia tus ventas',
});
const render_ = (on) =>
  render(
    <CostosTpContext.Provider value={on}>
      <MejoresCandidatasBlock itemId="MLA1" baselinePrice={1000} />
    </CostosTpContext.Provider>,
  );

beforeEach(() => {
  vi.clearAllMocks();
  // A band of 10-30 over the costo SI: 20 is in, the 45 over the Costo TP would be out.
  promocionesAPI.getHayMejoresCriterios.mockResolvedValue({ data: { c1_activo: true, c1_markup_min: 10, c1_markup_max: 30 } });
  promocionesAPI.getPromocionesItem.mockImplementation((_, tp) => Promise.resolve({ data: { promotions: [candidata(tp ? 45 : 20)] } }));
  promocionesAPI.getMarkupParaPrecio.mockImplementation((_, __, tp) => Promise.resolve({ data: { nuestro_markup: tp ? 40 : 18 } }));
});

describe('MejoresCandidatasBlock with "Costos TP"', () => {
  it('shows the figures over the Costo TP and picks with the limits over the costo SI', async () => {
    render_(true);
    expect(await screen.findByRole('group', { name: 'Promo sugerida SMART' })).toHaveTextContent('45,00%');
    expect(screen.getByRole('group', { name: 'Sin promo aplicada' })).toHaveTextContent('40,00%');
    expect(screen.queryByText(/20,00%|18,00%/)).not.toBeInTheDocument();
  });

  it('a candidate without a figure over the Costo TP shows none, never the other one', async () => {
    promocionesAPI.getPromocionesItem.mockImplementation((_, tp) => Promise.resolve({ data: { promotions: tp ? [] : [candidata(20)] } }));
    render_(true);
    const tarjeta = await screen.findByRole('group', { name: 'Promo sugerida SMART' });
    expect(tarjeta).toHaveTextContent('—');
    expect(tarjeta).not.toHaveTextContent('20,00%');
  });

  it('off, it reads once and shows what it always did', async () => {
    render_(false);
    expect(await screen.findByRole('group', { name: 'Promo sugerida SMART' })).toHaveTextContent('20,00%');
    await waitFor(() => expect(promocionesAPI.getPromocionesItem.mock.calls).toEqual([['MLA1']]));
  });
});
