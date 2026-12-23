/**
 * A cell's content with "Filas finas" on (tienda-a-pubml S8 + L7): main value with its markup beside it, and a
 * compact subordinate "c/ SO" line below only when the cell has sell out (so S.O is always visible at a glance in
 * every price column, while products without sell out stay one single line). Other secondary lines (c/IVA, the Rebate
 * block, Out of Cards, "(+x%)", campaign caps) stay in the tooltip. A click opens the normal inline editor.
 */
import { getMarkupColor } from './tiendaCellUtils';

/**
 * @param {object} props
 * @param {import('react').ReactNode} props.children The main value.
 * @param {Array<string|null|false|undefined>} [props.detalle] The hidden lines, in the normal cell's order.
 * @param {number|null} [props.markup] Shown beside the value (`decimales` digits), colored like the normal cell's.
 * @param {number} [props.decimales=2]
 * @param {{ texto: string, title?: string, topes?: Array<{ texto: string }> }|Array<{ texto: string, title?: string, topes?: Array<{ texto: string }> }>|null} [props.sellOut]
 *   Visible subordinate "c/ SO" summary (or list of summaries, e.g. Clásica + Rebate) from `sellOutResumen`; null/empty renders nothing.
 * @param {(event: import('react').MouseEvent) => void} [props.onClick] The normal cell's click (opens its editor).
 * @param {boolean} [props.editable] Marks the value as editable, like the normal cell does.
 */
export function CeldaFina({
  children, detalle = [], markup = null, decimales = 2, sellOut = null, onClick, editable = false,
}) {
  const sellOuts = (Array.isArray(sellOut) ? sellOut : [sellOut]).filter(Boolean);
  const lineas = [
    ...detalle,
    ...sellOuts.flatMap((so) => [so.texto, ...(so.topes?.map((t) => t.texto) ?? [])]),
  ].filter(Boolean);
  return (
    <span
      className={`tienda-celda-fina${editable ? ' editable-field' : ''}`}
      title={lineas.length ? lineas.join('\n') : undefined}
      onClick={onClick}
    >
      <span className="tienda-celda-fina__linea">
        {children}
        {markup !== null && markup !== undefined && (
          <span className="tienda-celda-fina__markup" style={{ color: getMarkupColor(markup) }}>
            {markup.toFixed(decimales)}%
          </span>
        )}
      </span>
      {sellOuts.map((so) => {
        const soTitle = [so.title, ...(so.topes?.map((t) => t.texto) ?? [])].filter(Boolean).join('\n') || undefined;
        return (
          <span key={so.texto} className="tienda-celda-fina__so" title={soTitle}>
            {so.texto}
          </span>
        );
      })}
    </span>
  );
}
