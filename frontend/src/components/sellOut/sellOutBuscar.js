import { productosAPI } from '../../services/api';

/**
 * The catalog search of the purchase product pickers (sell-in bonus, sell-out per-product amounts and reparto,
 * groups): `SellInBuscador` options. It asks for products not for sale too (`incluir_fuera_de_venta`): a product
 * moved to PRODUCCIÓN (#2738) is hidden from the sale lists, but it is still bought and billed.
 */
export const buscarProductos = (search) =>
  productosAPI.listar({ search, page_size: 10, incluir_fuera_de_venta: true }).then(({ data }) =>
    (data?.productos ?? []).map((p) => ({ key: p.item_id, label: `${p.codigo} · ${p.descripcion}`, sub: p.marca, producto: p })),
  );

/** Every catalog category for the sell-in bonus form, the ones of products not for sale included (#2738). */
export const categoriasDeCompra = () =>
  productosAPI.categorias({ incluir_fuera_de_venta: true }).then((response) => response.data?.categorias ?? []);
