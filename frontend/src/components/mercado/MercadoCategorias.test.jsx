/**
 * Categorías tab of Mercado (nubimetrics-plan.md PR6, use (c)): find a MercadoLibre category, then its top-100 ranking
 * (catalog, listings, brands, sellers or official stores, by units or revenue). No forecast or size: Nubimetrics
 * refuses them to a B2C account (orchestrator 10/12). No "ours" mark: the
 * ranking gives only a name (buscar 10/12). API mocked in the shapes of handoffs/nubimetrics-categorias-contrato.md.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import MercadoCategorias from './MercadoCategorias';
import { nubimetricsAPI } from '../../services/api';
import { CATEGORIAS_ROUTER, RANKING_ROUTERS } from './mercadoCategoriasFixtures';

vi.mock('../../services/api', () => ({
  nubimetricsAPI: { categorias: vi.fn(), ranking: vi.fn() },
}));

const rechazo = (status, message) => Object.assign(new Error(message), { response: { status, data: { error: { message } } } });

function mostrar() {
  return render(
    <MemoryRouter initialEntries={['/mercado']}>
      <Routes>
        <Route path="/mercado" element={<MercadoCategorias />} />
        <Route path="/ml-publicaciones" element={<p>Panel de Publicaciones ML</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

async function abrirRouters(user) {
  await user.type(screen.getByLabelText('Categoría'), 'router');
  await user.click(screen.getByRole('button', { name: 'Buscar categoría' }));
  await user.click(await screen.findByRole('button', { name: 'Ver Routers' }));
}

beforeEach(() => {
  vi.clearAllMocks();
  nubimetricsAPI.categorias.mockResolvedValue({ data: CATEGORIAS_ROUTER });
  nubimetricsAPI.ranking.mockResolvedValue({ data: RANKING_ROUTERS });
});

describe('Buscar categoría', () => {
  it('lists the categories that match, with their path and size', async () => {
    const user = userEvent.setup();
    mostrar();
    await user.type(screen.getByLabelText('Categoría'), '  router ');
    await user.click(screen.getByRole('button', { name: 'Buscar categoría' }));

    expect(nubimetricsAPI.categorias).toHaveBeenCalledWith({ buscar: 'router' });
    const tabla = await screen.findByRole('table', { name: 'Categorías encontradas' });
    expect(within(tabla).getByText('Routers')).toBeInTheDocument();
    expect(within(tabla).getByText('Computación > Conectividad y Redes > Routers')).toBeInTheDocument();
    expect(within(tabla).getByText('41.000')).toBeInTheDocument();
    expect(within(tabla).getByText('+8 %')).toBeInTheDocument();
    expect(within(tabla).getByText('−12 %')).toBeInTheDocument();
    expect(nubimetricsAPI.ranking).not.toHaveBeenCalled();
  });

  it('asks for at least 2 letters without spending a request', async () => {
    const user = userEvent.setup();
    mostrar();
    await user.type(screen.getByLabelText('Categoría'), 'r');
    await user.click(screen.getByRole('button', { name: 'Buscar categoría' }));

    expect(screen.getByRole('alert')).toHaveTextContent('Escribí al menos 2 letras');
    expect(nubimetricsAPI.categorias).not.toHaveBeenCalled();
  });

  it('says "Sin datos de mercado" and why when Nubimetrics is off', async () => {
    nubimetricsAPI.categorias.mockRejectedValue(rechazo(503, 'Nubimetrics está apagado'));
    const user = userEvent.setup();
    mostrar();
    await user.type(screen.getByLabelText('Categoría'), 'router');
    await user.click(screen.getByRole('button', { name: 'Buscar categoría' }));

    const sinDatos = await screen.findByRole('status');
    expect(sinDatos).toHaveTextContent('Sin datos de mercado');
    expect(sinDatos).toHaveTextContent('Nubimetrics está apagado');
  });

  it('says when no category matches', async () => {
    nubimetricsAPI.categorias.mockResolvedValue({ data: { ...CATEGORIAS_ROUTER, categorias: [] } });
    const user = userEvent.setup();
    mostrar();
    await user.type(screen.getByLabelText('Categoría'), 'zzz');
    await user.click(screen.getByRole('button', { name: 'Buscar categoría' }));

    expect(await screen.findByRole('status')).toHaveTextContent('Ninguna categoría coincide con «zzz».');
  });
});

describe('Ranking', () => {
  it('opens the catalog ranking by units of the last closed month', async () => {
    const user = userEvent.setup();
    mostrar();
    await abrirRouters(user);

    expect(nubimetricsAPI.ranking).toHaveBeenCalledWith('MLA1648-MLA1700-MLA430901', { tema: 'catalog', tipo: 'si' });
    const tabla = await screen.findByRole('table', { name: 'Ranking de Routers' });
    const filas = within(tabla).getAllByRole('row');
    expect(within(filas[1]).getByText('Extensor Demo WA850RE')).toBeInTheDocument();
    expect(within(filas[1]).getByText('2.200')).toBeInTheDocument();
    expect(within(filas[1]).getByText('+12 %')).toBeInTheDocument();
    expect(within(filas[1]).getByLabelText('Puesto: sube')).toBeInTheDocument();
    expect(within(filas[2]).getByLabelText('Puesto: baja')).toBeInTheDocument();
    expect(within(filas[3]).queryByLabelText(/Puesto:/)).not.toBeInTheDocument();
    expect(screen.getByText(/noviembre de 2026/)).toBeInTheDocument();
  });

  it('asks Nubimetrics again with Actualizar', async () => {
    const user = userEvent.setup();
    mostrar();
    await abrirRouters(user);
    await screen.findByRole('table', { name: 'Ranking de Routers' });

    await user.click(screen.getByRole('button', { name: 'Actualizar' }));
    expect(nubimetricsAPI.ranking).toHaveBeenLastCalledWith('MLA1648-MLA1700-MLA430901', { tema: 'catalog', tipo: 'si', actualizar: true });
  });

  it('forces only that one request: the next change reads the cache again', async () => {
    const user = userEvent.setup();
    mostrar();
    await abrirRouters(user);
    await screen.findByRole('table', { name: 'Ranking de Routers' });

    await user.click(screen.getByRole('button', { name: 'Actualizar' }));
    await user.click(screen.getByRole('radio', { name: 'Marcas' }));
    expect(nubimetricsAPI.ranking).toHaveBeenLastCalledWith('MLA1648-MLA1700-MLA430901', { tema: 'brands', tipo: 'si' });
  });

  it('asks again by brand and revenue, and for another month', async () => {
    const user = userEvent.setup();
    mostrar();
    await abrirRouters(user);
    await screen.findByRole('table', { name: 'Ranking de Routers' });

    expect(screen.getByRole('radio', { name: 'Tiendas oficiales' })).toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Marcas' }));
    expect(nubimetricsAPI.ranking).toHaveBeenLastCalledWith('MLA1648-MLA1700-MLA430901', { tema: 'brands', tipo: 'si' });
    await user.click(screen.getByRole('radio', { name: 'Facturación' }));
    expect(nubimetricsAPI.ranking).toHaveBeenLastCalledWith('MLA1648-MLA1700-MLA430901', { tema: 'brands', tipo: 'gmv' });
    await user.selectOptions(screen.getByLabelText('Mes'), '2026-10');
    expect(nubimetricsAPI.ranking).toHaveBeenLastCalledWith('MLA1648-MLA1700-MLA430901', { tema: 'brands', tipo: 'gmv', mes: '2026-10' });
  });

  it('says which month it shows when the asked one had no data', async () => {
    nubimetricsAPI.ranking.mockResolvedValue({ data: { ...RANKING_ROUTERS, mes: '2026-10', mes_pedido: '2026-11' } });
    const user = userEvent.setup();
    mostrar();
    await abrirRouters(user);

    expect(await screen.findByText(/octubre de 2026 \(no había datos de noviembre de 2026\)/)).toBeInTheDocument();
  });

  it('shows the reason of an empty month', async () => {
    nubimetricsAPI.ranking.mockResolvedValue({ data: { ...RANKING_ROUTERS, filas: [], sin_datos: 'Nubimetrics no tiene ranking de ese mes' } });
    const user = userEvent.setup();
    mostrar();
    await abrirRouters(user);

    expect(await screen.findByRole('status')).toHaveTextContent('Nubimetrics no tiene ranking de ese mes');
  });

  it('shows only the reason when Nubimetrics says there is no data but sends rows', async () => {
    nubimetricsAPI.ranking.mockResolvedValue({ data: { ...RANKING_ROUTERS, sin_datos: 'Nubimetrics no tiene ranking de ese mes' } });
    const user = userEvent.setup();
    mostrar();
    await abrirRouters(user);

    expect(await screen.findByRole('status')).toHaveTextContent('Nubimetrics no tiene ranking de ese mes');
    expect(screen.queryByRole('table', { name: 'Ranking de Routers' })).not.toBeInTheDocument();
  });
});

describe('Volver', () => {
  it('goes back to the category list', async () => {
    const user = userEvent.setup();
    mostrar();
    await abrirRouters(user);
    await user.click(screen.getByRole('button', { name: 'Otra categoría' }));
    expect(screen.getByRole('table', { name: 'Categorías encontradas' })).toBeInTheDocument();
  });
});
