/**
 * The new Tienda table's columns (TableShell definitions). Every cell renders the same content component today's
 * table renders (`TiendaCells`, `SugeridoCell`, ...), so both tables show and edit a row the same way. Column keys
 * are the server sort keys (`orden_campos`), so a header click sorts through the page's own ordering handler.
 */
import {
  DescripcionCell, CostoListaCell, CostoSiListaCell, ClasicaCell, WebTarjetaCell, CuotaCell,
} from './TiendaCells';
import { SugeridoCell } from './SugeridoCell';
import { enDolares } from '../../utils/tiendaMoneda';
import { GremioCell } from './GremioCell';
import { WebTransfCell } from './WebTransfCell';
import { StockConOc } from '../StockOcChip';

const CUOTAS = ['3', '6', '9', '12'];

/**
 * The price columns the keyboard walks (useTiendaKeyboard), by column key, with the name the keyboard edit starter
 * (`useTiendaPricing.iniciarEdicionDesdeTeclado`) knows each one by. Costo and Costo SI are not navigable, like today.
 */
export const COLUMNAS_NAVEGABLES = {
  precio_clasica: 'precio_clasica',
  precio_sugerido: 'precio_sugerido',
  precio_gremio: 'precio_gremio',
  web_transf: 'precio_web_transf',
  web_tarjeta: 'web_tarjeta',
  ...Object.fromEntries(CUOTAS.map((n) => [`precio_${n}_cuotas`, `cuotas_${n}`])),
};

/** The keyboard's columns for the table's shown columns (picker order, hidden ones left out). */
export function columnasNavegablesDe(columnasVisibles) {
  return columnasVisibles.map((c) => COLUMNAS_NAVEGABLES[c.key]).filter(Boolean);
}

/**
 * @param {object} ctx The page's cell context (see `Tienda.jsx` `cellCtx`) plus the table's own inputs:
 *   `productos`, `productosSeleccionados`, `seleccionarTodos`, `toggleSeleccion` (useTiendaSelection),
 *   `puedeVerWebTarjeta`, `vistaModoPrecioGremioUSD`, `vistaModoPrecioSugeridoUSD`, `navegacion` (the keyboard's active cell,
 *   `{itemId, columna}` or null) and `densa` ("Filas finas": each cell shows one line, its other lines in a
 *   tooltip). Every column is returned; the column picker
 *   (`layoutView`) decides which show, in which order and how wide. Keys are stable: saved layouts use them.
 */
export function buildTiendaColumns(ctx) {
  const {
    productos, productosSeleccionados, seleccionarTodos, toggleSeleccion,
    puedeVerWebTarjeta, vistaModoPrecioGremioUSD, navegacion, densa, puedeVerCostos,
  } = ctx;

  // A navigable cell carries its keyboard column, and the active one says so (Tienda.css paints its cell and row).
  // The wrapper is always there (`display: contents`), so moving the active cell never remounts a cell's content.
  // "Filas finas" cells hold one inline line, so there the wrapper is a span; normal cells stack block lines.
  const Marcador = densa ? 'span' : 'div';
  const navegable = (key, render) => (p) => (
    <Marcador
      className="tienda-nav-cell"
      data-nav-col={COLUMNAS_NAVEGABLES[key]}
      data-celda-activa={
        navegacion && navegacion.itemId === p.item_id && navegacion.columna === COLUMNAS_NAVEGABLES[key] ? '' : undefined
      }
    >
      {render(p)}
    </Marcador>
  );
  const price = (key, header, group, render, width = 160) => ({
    key, header, group, width, sortable: true, render: COLUMNAS_NAVEGABLES[key] ? navegable(key, render) : render,
  });

  // TableShell pins only its first column: the selection lives in the Código cell, pinned with it.
  const codigo = {
    key: 'codigo',
    header: 'Código',
    group: 'Producto',
    // As wide as its longest code (packs end in "X5"): a code is never cut.
    width: 150,
    fit: true,
    sortable: true,
    headerControl: (
      <input
        type="checkbox"
        aria-label="Seleccionar todos"
        checked={productosSeleccionados.size === productos.length && productos.length > 0}
        onChange={seleccionarTodos}
        className="cursor-pointer tienda-tabla-check"
      />
    ),
    render: (p) => (
      <span className="tienda-tabla-codigo">
        <input
          type="checkbox"
          aria-label={`Seleccionar ${p.codigo}`}
          checked={productosSeleccionados.has(p.item_id)}
          onChange={(e) => toggleSeleccion(p.item_id, e.shiftKey)}
          onClick={(e) => e.stopPropagation()}
          className="cursor-pointer tienda-tabla-check"
        />
        {p.codigo}
      </span>
    ),
  };

  return [
    codigo,
    { key: 'descripcion', header: 'Descripción', group: 'Producto', width: 300, minWidth: 200, fill: true, sortable: true, render: (p) => <DescripcionCell p={p} ctx={ctx} /> },
    { key: 'marca', header: 'Marca', group: 'Producto', width: 100, sortable: true, render: (p) => p.marca },
    { key: 'stock', header: 'Stock', group: 'Producto', width: 130, align: 'center', sortable: true, render: (p) => <StockConOc stock={p.stock} ocPendiente={p.oc_pendiente} /> },
    // The list cost is not costo SI: without `productos.ver_costos` the endpoint ignores sorting by it.
    { ...price('costo', 'Costo', 'Costos', (p) => <CostoListaCell p={p} />, 110), sortable: puedeVerCostos !== false },
    price('costo_si', 'Costo SI', 'Costos', (p) => <CostoSiListaCell p={p} />, 120),
    price('precio_clasica', 'Precio Clásica', 'Mercado Libre', (p) => <ClasicaCell p={p} ctx={ctx} />, 140),
    price('precio_sugerido', `Precio Sugerido ${enDolares(ctx.vistaModoPrecioSugeridoUSD, ctx.dolarVenta) ? 'USD' : 'ARS'}`, 'Lista', (p) => <SugeridoCell p={p} ctx={ctx} />, 150),
    price('precio_gremio', `Precio Gremio ${vistaModoPrecioGremioUSD ? 'USD' : 'ARS'}`, 'Lista', (p) => <GremioCell p={p} ctx={ctx} />, 160),
    price('web_transf', 'Web Transf.', 'Web', (p) => <WebTransfCell p={p} ctx={ctx} />, 160),
    // Same gate as today's table: without the permission the column does not exist (nor is it in the picker).
    ...(puedeVerWebTarjeta ? [price('web_tarjeta', 'Web Tarjeta', 'Web', (p) => <WebTarjetaCell p={p} ctx={ctx} />, 110)] : []),
    // Off by default (TiendaTabla's picker defaults): the picker turns them on.
    ...CUOTAS.map((n) => price(`precio_${n}_cuotas`, `${n} Cuotas`, 'Cuotas', (p) => <CuotaCell p={p} ctx={ctx} cuotas={n} />, 120)),
  ];
}
