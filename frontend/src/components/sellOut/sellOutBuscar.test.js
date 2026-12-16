import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../services/api', () => ({
  productosAPI: { listar: vi.fn(), categorias: vi.fn() },
}));

import { productosAPI } from '../../services/api';
import { buscarProductos, categoriasDeCompra } from './sellOutBuscar';

describe('purchase pickers (sell-in / sell-out)', () => {
  beforeEach(() => vi.clearAllMocks());

  it('searches the whole catalog, products not for sale included (PRODUCCIÓN, #2738)', async () => {
    productosAPI.listar.mockResolvedValue({
      data: { productos: [{ item_id: 3443, codigo: 'NBD4-16', descripcion: 'MEMORIA', marca: 'GAUSS' }] },
    });

    const opciones = await buscarProductos('nbd4');

    expect(productosAPI.listar).toHaveBeenCalledWith({ search: 'nbd4', page_size: 10, incluir_fuera_de_venta: true });
    expect(opciones.map((o) => o.label)).toEqual(['NBD4-16 · MEMORIA']);
  });

  it('asks for every category, the ones of products not for sale included', async () => {
    productosAPI.categorias.mockResolvedValue({ data: { categorias: ['MEMORIAS RAM', 'PRODUCCIÓN'] } });

    await expect(categoriasDeCompra()).resolves.toEqual(['MEMORIAS RAM', 'PRODUCCIÓN']);
    expect(productosAPI.categorias).toHaveBeenCalledWith({ incluir_fuera_de_venta: true });
  });
});
