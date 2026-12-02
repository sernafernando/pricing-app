/**
 * A cell's content with "Filas finas" on (tienda-a-pubml S8, Daniela D3b "Vista compacta: recuperar una como la
 * anterior"): one line with the main value and, like the old table, its markup beside it. Every secondary line the
 * normal cell stacks (c/IVA, c/ SO, the Rebate block, Out of Cards, "(+x%)", ...) goes into the cell's tooltip, so
 * nothing is lost. A click does what a click on the normal cell does (its inline edit), and an open editor shows the
 * normal cell: the row grows only while editing.
 */
import { getMarkupColor } from './tiendaCellUtils';

/**
 * @param {object} props
 * @param {import('react').ReactNode} props.children The main value.
 * @param {Array<string|null|false|undefined>} [props.detalle] The hidden lines, in the normal cell's order.
 * @param {number|null} [props.markup] Shown beside the value (`decimales` digits), colored like the normal cell's.
 * @param {(event: import('react').MouseEvent) => void} [props.onClick] The normal cell's click (opens its editor).
 * @param {boolean} [props.editable] Marks the value as editable, like the normal cell does.
 */
export function CeldaFina({ children, detalle = [], markup = null, decimales = 2, onClick, editable = false }) {
  const lineas = detalle.filter(Boolean);
  return (
    <span
      className={`tienda-celda-fina${editable ? ' editable-field' : ''}`}
      title={lineas.length ? lineas.join('\n') : undefined}
      onClick={onClick}
    >
      {children}
      {markup !== null && markup !== undefined && (
        <span className="tienda-celda-fina__markup" style={{ color: getMarkupColor(markup) }}>
          {markup.toFixed(decimales)}%
        </span>
      )}
    </span>
  );
}
