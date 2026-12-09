import { useEffect, useMemo, useRef, useState } from 'react';
import api from '../../services/api';
import { isSinProducto } from '../../utils/metricasMlCanal';

const URL = '/ml-publications/view/rotacion';
// The backend's own limit (`ROTACION_MAX_ITEMS`): a longer list ("Todos") goes in parts.
const POR_PEDIDO = 500;

/** The product a board row's rotation figures are of: its own (a product row, a publication row, a group's product
 * leaf); none for a group row or "sin producto". */
export const productoDeFila = (row) =>
  (row.level && row.level !== 'product') || isSinProducto(row) ? null : row.product_item_id ?? null;

/**
 * The Auditoría de stock's Rotación figures (Cobertura, Veces) of the products on the board (metricas-rotacion L1),
 * by product id, read only while one of those columns is shown (`enabled`): the rows and the rows they opened into
 * (`subRows`), each product asked once per visit. A failed read leaves its products without figures (a dash) until
 * the rows change, never the board broken.
 *
 * @param {Array<object>} rows The board's rows.
 * @param {Record<string, {rows?: Array<object>}>} subRows What open rows opened into.
 * @param {boolean} enabled Whether a rotation column is shown.
 * @returns {Map<number, object>} item_id -> the figures (`RotacionProducto`).
 */
export default function useBoardRotacion(rows, subRows, enabled) {
  const [figuras, setFiguras] = useState(() => new Map());
  const pedidos = useRef(new Set());

  const ids = useMemo(() => {
    if (!enabled) return [];
    const todas = [...rows, ...Object.values(subRows ?? {}).flatMap((state) => state?.rows ?? [])];
    return [...new Set(todas.map(productoDeFila).filter((id) => id != null && id > 0))];
  }, [rows, subRows, enabled]);

  useEffect(() => {
    const faltan = ids.filter((id) => !pedidos.current.has(id));
    for (const id of faltan) pedidos.current.add(id);
    for (let i = 0; i < faltan.length; i += POR_PEDIDO) {
      const parte = faltan.slice(i, i + POR_PEDIDO);
      api
        .get(URL, { params: { item_ids: parte.join(',') } })
        .then(({ data }) =>
          setFiguras((previas) => {
            const nuevas = new Map(previas);
            for (const fila of data?.rows ?? []) nuevas.set(fila.item_id, fila);
            return nuevas;
          }),
        )
        .catch(() => {
          // Without figures for now (the cells read "—"); asked again the next time the rows change.
          for (const id of parte) pedidos.current.delete(id);
        });
    }
  }, [ids]);

  return figuras;
}
