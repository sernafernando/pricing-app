/**
 * The new Tienda table ("Probar vista nueva", tienda-a-pubml S7): the kit's TableShell with Tienda's columns in
 * groups, the page's server sort (Shift+click adds a column), its selection and its row colors. The page keeps
 * every other piece (stats, filters, pagination, selection bar, modals) and feeds this table the same state.
 */
import { TableShell } from '../kit';
import { buildTiendaColumns } from './tiendaColumns';
import { COLORES_DISPONIBLES } from './tiendaCellUtils';

// Long pages ("Todos") render only the rows in view.
const VIRTUALIZE_FROM = 200;

/** The page's `[{columna, direccion}]` as TableShell's sort: the first column leads, `keys` numbers them all. */
function sortDeOrden(ordenColumnas) {
  if (!ordenColumnas?.length) return undefined;
  const keys = ordenColumnas.map((o) => ({ key: o.columna, dir: o.direccion }));
  return { ...keys[0], keys };
}

/** A marked row's tone, from the same theme tokens the `row-color-*` classes paint with. */
function tonoDeFila(producto) {
  const color = producto.color_marcado_tienda
    ? COLORES_DISPONIBLES.find((c) => c.id === producto.color_marcado_tienda)
    : null;
  return color ? { background: color.color, text: color.colorTexto, label: color.nombre } : null;
}

/**
 * @param {object} props
 * @param {Array<object>} props.productos
 * @param {Array<{columna: string, direccion: 'asc'|'desc'}>} props.ordenColumnas
 * @param {(columna: string, event: import('react').MouseEvent) => void} props.onOrdenar The page's ordering handler.
 * @param {object} props.ctx See `buildTiendaColumns`.
 */
export default function TiendaTabla({ productos, ordenColumnas, onOrdenar, ctx }) {
  const columns = buildTiendaColumns({ ...ctx, productos });
  return (
    <div className="tienda-tabla-nueva">
      <TableShell
        columns={columns}
        rows={productos}
        getRowKey={(p) => p.item_id}
        sort={sortDeOrden(ordenColumnas)}
        onSort={onOrdenar}
        getRowTone={tonoDeFila}
        virtualizeFrom={VIRTUALIZE_FROM}
        ariaLabel="Productos de Tienda"
        emptyMessage="No hay productos para mostrar"
      />
    </div>
  );
}
