/**
 * Owner 17/12: "Agregar las promos y sacar rebate a la columna clásica de tienda. Centrar el stock en la columna".
 * Owner 21/12 (fix): "está mal lo de promo en clásica, dije que había que traer la promo activa correspondiente al
 * precio de clásica que figura con todo el detalle de la promo tal como se ve en publicaciones ml y dice pvp y otro
 * precio al de clásica, no tiene sentido."
 *
 * Precio Clásica shows the promotion ACTIVE on the Clásica publication (`promos_clasica_activas`, the Publicaciones ML
 * panel's "Activa ahora" rows) with the panel's detail, in every view (normal, "Filas finas", the phone card). Never
 * the best offer across listings (`mejor_oferta_*`) nor a PVP price; nothing without an active promotion. The Stock
 * column stays centered.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';

vi.mock('../../contexts/PermisosContext', () => ({ usePermisos: () => ({ tienePermiso: () => true }) }));
vi.mock('../../services/api', () => ({
  promocionesAPI: {
    getPromocionesItem: vi.fn(),
    confirmarSinPromosML: vi.fn(() => Promise.resolve({ data: {} })),
  },
}));

import { ClasicaCell } from './TiendaCells';
import TiendaTarjetas from './TiendaTarjetas';
import { buildTiendaColumns } from './tiendaColumns';
import MlaPromocionesPanel from '../promociones/MlaPromocionesPanel';
import { promocionesAPI } from '../../services/api';

// As `GET /promociones/item/{mla}` returns it for the Clásica publication, and the Tienda row carries it.
const PROMO_ACTIVA = {
  mla: 'MLA100',
  promotion_id: 'P-ACT',
  promotion_type: 'SMART',
  status: 'started',
  application_status: 'active',
  name: 'Campaña Navidad',
  price: 85000,
  original_price: 90000,
  start_date: '2026-12-20T12:00:00',
  finish_date: '2026-12-27T12:00:00',
  payload: { seller_percentage: 6, meli_percentage: 4 },
  nuestro_markup: 8.25,
  markup_sell_in_out: 9.5,
};

const FILA = {
  item_id: 1,
  codigo: 'SKU-UNO',
  descripcion: 'Producto uno',
  stock: 5,
  precio_lista_ml: 90000,
  markup: 10,
  participa_rebate: true,
  precio_rebate: 85500,
  markup_rebate: 4,
  out_of_cards: true,
  // The best offer across listings: never shown in Clásica.
  mejor_oferta_precio: 80000,
  mejor_oferta_markup: 0.152,
  mejor_oferta_porcentaje_rebate: 5,
  mejor_oferta_monto_rebate: 4000,
  mejor_oferta_fecha_hasta: '2026-12-31',
  mejor_oferta_pvp_seller: 76000,
  promos_clasica_activas: [PROMO_ACTIVA],
  sell_in_out: {
    sell_in: null,
    sell_out: { rebate: { monto_unit: 500, campana_ids: [3] } },
    markups_sell_in: {},
    markups_sell_in_out: { rebate: 6 },
  },
};

// The best offer is there, but the Clásica publication has no active promotion.
const SIN_PROMO = { ...FILA, promos_clasica_activas: [] };

const NUNCA = /PVP|80\.000|76\.000|Rebate|Out of Cards|En cards|85\.500/;

describe('Tienda Precio Clásica: the promotion active on the Clásica publication', () => {
  it('shows the active promotion with the panel detail: type, name, dates, costs, price, Tu markup and c/ SO', () => {
    const { container } = render(<ClasicaCell p={FILA} />);

    const promo = container.querySelector('[data-rol="promo-clasica"]');
    expect(promo).not.toBeNull();
    expect(within(promo).getByText('SMART')).toBeInTheDocument();
    expect(within(promo).getByText('Aplicada')).toBeInTheDocument();
    expect(within(promo).getByText('Campaña Navidad')).toBeInTheDocument();
    expect(within(promo).getByText('20/12 – 27/12')).toBeInTheDocument();
    expect(within(promo).getByText('Costo vendedor: 6% · Cofinanciación ML: 4%')).toBeInTheDocument();
    expect(within(promo).getByText('$85.000')).toBeInTheDocument();
    expect(within(promo).getByText('$90.000').tagName).toBe('S');
    expect(promo).toHaveTextContent('Tu markup: 8.3%');
    expect(promo).toHaveTextContent('c/ SO');
    expect(container).not.toHaveTextContent(NUNCA);
  });

  it('is the same detail the Publicaciones ML panel shows under "Activa ahora" for that promotion', async () => {
    promocionesAPI.getPromocionesItem.mockResolvedValue({ data: { promotions: [PROMO_ACTIVA] } });
    const panel = render(
      <MlaPromocionesPanel mla="MLA100" promosCacheRef={{ current: new Map() }} pullOnOpen={false} sections />,
    );
    const activa = await screen.findByRole('region', { name: 'Activa ahora' });
    const fila = activa.querySelector('li');
    const textos = (el, sel) => [...el.querySelectorAll(sel)].map((n) => n.textContent);
    const esperado = {
      badges: textos(fila, '[class*="badge"]'),
      name: fila.querySelector('[class*="promoName"]').textContent,
      dates: fila.querySelector('[class*="promoDates"]').textContent,
      cost: fila.querySelector('[class*="promoSmartCost"]').textContent,
      price: fila.querySelector('[class*="promoPrice"]').textContent,
      markup: fila.querySelector('[class*="promoMarkup"]').textContent,
    };
    panel.unmount();

    const { container } = render(<ClasicaCell p={FILA} />);
    const promo = container.querySelector('[data-rol="promo-clasica"]');
    expect({
      badges: textos(promo, '[class*="badge"]'),
      name: promo.querySelector('[class*="promoName"]').textContent,
      dates: promo.querySelector('[class*="promoDates"]').textContent,
      cost: promo.querySelector('[class*="promoSmartCost"]').textContent,
      price: promo.querySelector('[class*="promoPrice"]').textContent,
      markup: promo.querySelector('[class*="promoMarkup"]').textContent,
    }).toEqual(esperado);
  });

  it('shows nothing without an active promotion on the Clásica publication, never the best offer', () => {
    const { container } = render(<ClasicaCell p={SIN_PROMO} />);

    expect(container.querySelector('[data-rol="promo-clasica"]')).toBeNull();
    expect(container).toHaveTextContent('$90.000');
    expect(container).not.toHaveTextContent(NUNCA);
    expect(container).not.toHaveTextContent('Promo');
  });

  it('"Filas finas" keeps one line and moves the promotion detail to the tooltip', () => {
    const { container } = render(<ClasicaCell p={FILA} ctx={{ densa: true }} />);

    const titulo = container.querySelector('.tienda-celda-fina').getAttribute('title');
    expect(titulo).toContain('Promo activa: SMART · Campaña Navidad');
    expect(titulo).toContain('20/12 – 27/12');
    expect(titulo).toContain('Costo vendedor: 6% · Cofinanciación ML: 4%');
    expect(titulo).toContain('$85.000 (antes $90.000)');
    expect(titulo).toContain('Tu markup: 8.3%');
    expect(titulo).not.toMatch(NUNCA);
  });

  it('"Filas finas" without an active promotion has no promo in the tooltip', () => {
    const { container } = render(<ClasicaCell p={SIN_PROMO} ctx={{ densa: true }} />);

    expect(container.querySelector('.tienda-celda-fina').getAttribute('title') ?? '').not.toMatch(/Promo|PVP|80\.000/);
  });

  it('the phone card shows the active promotion under Clásica', () => {
    render(
      <TiendaTarjetas productos={[FILA]} ctx={{}} visibles={new Set(['precio_clasica'])} onAbrirFila={() => {}} />,
    );

    const clasica = screen.getByText('Clásica').closest('[data-precio]');
    expect(
      within(clasica).getByText(
        'Promo activa: SMART · Campaña Navidad · 20/12 – 27/12 · Costo vendedor: 6% · Cofinanciación ML: 4% · '
          + '$85.000 (antes $90.000) · Tu markup: 8.3% · c/ SO 9.5%',
      ),
    ).toBeInTheDocument();
    expect(clasica).not.toHaveTextContent(/PVP|80\.000|Reb /);
  });

  it('the phone card shows no promo line without an active promotion', () => {
    render(
      <TiendaTarjetas productos={[SIN_PROMO]} ctx={{}} visibles={new Set(['precio_clasica'])} onAbrirFila={() => {}} />,
    );

    expect(screen.getByText('Clásica').closest('[data-precio]')).not.toHaveTextContent(/Promo|80\.000/);
  });
});

describe('Tienda Stock column', () => {
  it('is centered in the new table', () => {
    const cols = buildTiendaColumns({ productos: [], productosSeleccionados: new Set(), puedeVerCostos: true });
    expect(cols.find((c) => c.key === 'stock').align).toBe('center');
  });
});
