/**
 * Rentabilidad Ventas por fuera: sales without a known cost (costo SI interface §7; the endpoint returns null costo, ganancia
 * and markup when no sale of a card has a cost, and counts the lines without one in `ventas_sin_costo`). Those figures
 * read "Sin costo", never "$0", and a card (and the totals) with sales without cost says how many and that they add
 * nothing to the cost or the ganancia.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import TabRentabilidadFuera from './TabRentabilidadFuera';
import api from '../services/api';

vi.mock('../services/api', () => ({ default: { get: vi.fn() } }));
vi.mock('./ModalOffset', () => ({ default: () => null }));

const card = (nombre, figures) => ({
  nombre,
  tipo: 'marca',
  identificador: nombre,
  offset_total: 0,
  desglose_offsets: null,
  ...figures,
});

const RESPUESTA = {
  cards: [
    card('ACME', { total_ventas: 2, monto_venta: 1500, costo_total: 600, ganancia: 400, markup_promedio: 66.67, ventas_sin_costo: 1, ganancia_con_offset: 400, markup_con_offset: 66.67 }),
    card('CERO', { total_ventas: 1, monto_venta: 300, costo_total: null, ganancia: null, markup_promedio: null, ventas_sin_costo: 1, ganancia_con_offset: null, markup_con_offset: null }),
    card('FULL', { total_ventas: 1, monto_venta: 1100, costo_total: 650, ganancia: 450, markup_promedio: 69.23, ventas_sin_costo: 0, ganancia_con_offset: 450, markup_con_offset: 69.23 }),
  ],
  totales: card('TOTAL', { total_ventas: 4, monto_venta: 2900, costo_total: 1250, ganancia: 850, markup_promedio: 68, ventas_sin_costo: 2, ganancia_con_offset: 850, markup_con_offset: 68 }),
  filtros_aplicados: { nivel_agrupacion: 'marca' },
};

beforeEach(() => {
  vi.mocked(api.get).mockReset();
  vi.mocked(api.get).mockImplementation((url) =>
    Promise.resolve({ data: url.endsWith('/filtros') ? { marcas: [], categorias: [], subcategorias: [] } : RESPUESTA }),
  );
});

const renderTab = () =>
  render(
    <MemoryRouter>
      <TabRentabilidadFuera fechaDesde="2026-01-01" fechaHasta="2026-01-31" />
    </MemoryRouter>,
  );

// The card holding the heading `nombre`.
const cardDe = async (nombre) => (await screen.findByRole('heading', { name: nombre })).parentElement.parentElement;
// Intl writes "$\u00a00": compare with a plain space.
const texto = (el) => el.textContent.replace(/\u00a0/g, ' ');

describe('TabRentabilidadFuera with sales without cost', () => {
  it('a card without any costed sale shows "Sin costo" for costo, ganancia and markup, never $0', async () => {
    renderTab();
    const cero = await cardDe('CERO');

    const marcas = within(cero).getAllByLabelText('Sin costo');
    expect(marcas).toHaveLength(3);
    for (const marca of marcas) expect(marca.textContent).toBe('Sin costo');
    expect(texto(cero)).not.toMatch(/\$ ?0(?![\d.])/);
    expect(texto(cero)).not.toMatch(/(^|[^\d.,])0(\.00)?%/);
    expect(within(cero).getByText('1 venta sin costo: no suman al costo ni a la ganancia')).toBeTruthy();
  });

  it('a card with some sales without cost keeps its costed figures and says how many have none', async () => {
    renderTab();
    const acme = await cardDe('ACME');

    expect(within(acme).queryAllByLabelText('Sin costo')).toHaveLength(0);
    expect(texto(acme)).toContain('$ 600');
    expect(texto(acme)).toContain('66.67%');
    expect(within(acme).getByText('1 venta sin costo: no suman al costo ni a la ganancia')).toBeTruthy();
  });

  it('the totals say how many sales have no cost (plural)', async () => {
    renderTab();

    expect(await screen.findByText('2 ventas sin costo: no suman al costo ni a la ganancia')).toBeTruthy();
  });

  it('a card with every sale costed is unchanged: no "Sin costo", no note', async () => {
    renderTab();
    const full = await cardDe('FULL');

    expect(within(full).queryAllByLabelText('Sin costo')).toHaveLength(0);
    expect(within(full).queryByText(/sin costo:/)).toBeNull();
    expect(texto(full)).toContain('$ 650');
    expect(texto(full)).toContain('69.23%');
  });

  it('totals without any costed sale colour no ganancia green: null is not a profit', async () => {
    const sinCosto = { costo_total: null, ganancia: null, markup_promedio: null, ganancia_con_offset: null, markup_con_offset: null, offset_total: -100 };
    vi.mocked(api.get).mockImplementation((url) =>
      Promise.resolve({
        data: url.endsWith('/filtros')
          ? { marcas: [], categorias: [], subcategorias: [] }
          : { ...RESPUESTA, totales: { ...RESPUESTA.totales, ...sinCosto } },
      }),
    );
    renderTab();

    for (const etiqueta of ['Ganancia', 'Ganancia c/Offset']) {
      const valor = (await screen.findByText(etiqueta, { selector: 'span' })).nextElementSibling;
      expect(valor.style.color).toBe('');
    }
  });
});

describe('TabRentabilidadFuera with a figure permission missing', () => {
  it('a hidden cost and markup show *** (never "Sin costo") and the ganancia $ stays', async () => {
    const oculto = { costo_total: null, markup_promedio: null, markup_con_offset: null };
    vi.mocked(api.get).mockImplementation((url) =>
      Promise.resolve({
        data: url.endsWith('/filtros')
          ? { marcas: [], categorias: [], subcategorias: [] }
          : { ...RESPUESTA, cards: RESPUESTA.cards.map((c) => ({ ...c, ...oculto })) },
      }),
    );
    render(
      <MemoryRouter>
        <TabRentabilidadFuera fechaDesde="2026-01-01" fechaHasta="2026-01-31" puedeVerCosto={false} puedeVerMarkup={false} />
      </MemoryRouter>,
    );
    const acme = await cardDe('ACME');

    expect(within(acme).queryAllByLabelText('Sin costo')).toHaveLength(0);
    expect(within(acme).getAllByText('***')).toHaveLength(2);
    for (const oculto of within(acme).getAllByText('***')) expect(oculto.style.color).toBe('');
    expect(texto(acme)).toContain('$ 400');
  });

  it('without ver_ganancia the offsets are not shown (the backend sends them blank)', async () => {
    const sinGanancia = { ganancia: null, ganancia_con_offset: null, offset_total: null };
    vi.mocked(api.get).mockImplementation((url) =>
      Promise.resolve({
        data: url.endsWith('/filtros')
          ? { marcas: [], categorias: [], subcategorias: [] }
          : { ...RESPUESTA, cards: RESPUESTA.cards.map((c) => ({ ...c, ...sinGanancia })) },
      }),
    );
    render(
      <MemoryRouter>
        <TabRentabilidadFuera fechaDesde="2026-01-01" fechaHasta="2026-01-31" puedeVerGanancia={false} />
      </MemoryRouter>,
    );
    const acme = await cardDe('ACME');

    expect(within(acme).queryByText('Offset:')).toBeNull();
  });

  it('with ver_markup but not ver_ganancia the markup c/offset stays and the offset amount is ***', async () => {
    const sinGanancia = { ganancia: null, ganancia_con_offset: null, offset_total: null };
    const conOffset = (c) => (c.nombre === 'ACME' ? { ...c, ...sinGanancia, markup_con_offset: 80 } : { ...c, ...sinGanancia });
    vi.mocked(api.get).mockImplementation((url) =>
      Promise.resolve({
        data: url.endsWith('/filtros')
          ? { marcas: [], categorias: [], subcategorias: [] }
          : { ...RESPUESTA, cards: RESPUESTA.cards.map(conOffset) },
      }),
    );
    render(
      <MemoryRouter>
        <TabRentabilidadFuera fechaDesde="2026-01-01" fechaHasta="2026-01-31" puedeVerGanancia={false} />
      </MemoryRouter>,
    );
    const acme = await cardDe('ACME');
    const full = await cardDe('FULL');

    expect(within(acme).getByText('Markup c/Off:')).toBeTruthy();
    expect(texto(acme)).toContain('80.00%');
    expect(within(acme).getByText('Offset:').nextSibling.textContent).toBe('***');
    expect(within(full).queryByText('Markup c/Off:')).toBeNull();
  });
});
