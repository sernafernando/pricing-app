import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../services/api';

/** Item-base groups per page: with their variants, well under the Tienda listing's 500 `item_ids`. */
export const GRUPOS_POR_PAGINA = 20;

const VACIO = { total: 0, columnas: [], grupos: [], facetas: [] };

/**
 * The Notebooks / PCs catalog of Tienda (`GET /catalogo-equipos`): the page of item-base groups, the spec columns and
 * the component filters, for `tipo` (`notebook` | `pc`; null: the views are off and nothing is asked).
 *
 * The component filters (`{campo: [valor, ...]}`) and "Con stock" live here and are dropped when the view changes
 * type; `onCambioFiltro` is told of each change (the page goes back to page 1). Only the latest answer is shown: an
 * older, slower one is dropped.
 *
 * @param {object} params
 * @param {'notebook'|'pc'|null} params.tipo
 * @param {string} params.q The page's search.
 * @param {number} params.page
 * @param {() => void} [params.onCambioFiltro]
 */
export function useCatalogoEquipos({ tipo, q, page, onCambioFiltro, showToast }) {
  const [datos, setDatos] = useState(VACIO);
  const [loading, setLoading] = useState(false);
  const [filtros, setFiltros] = useState({});
  const [conStock, setConStockState] = useState(false);
  const seq = useRef(0);

  useEffect(() => {
    // Kept as they are when already empty, so entering a view asks for its page once.
    setFiltros((previos) => (Object.keys(previos).length ? {} : previos));
    setConStockState(false);
    setDatos(VACIO);
  }, [tipo]);

  useEffect(() => {
    if (!tipo) return;
    const actual = ++seq.current;
    setLoading(true);
    const params = {
      tipo,
      page,
      page_size: GRUPOS_POR_PAGINA,
      ...(q ? { q } : {}),
      ...(conStock ? { con_stock: true } : {}),
      filtro: Object.entries(filtros).flatMap(([campo, valores]) => valores.map((v) => `${campo}:${v}`)),
    };
    // `filtro` repeats (filtro=a&filtro=b), as the endpoint reads it.
    api.get('/catalogo-equipos', { params, paramsSerializer: { indexes: null } })
      .then((res) => {
        if (actual === seq.current) setDatos(res.data ?? VACIO);
      })
      .catch(() => {
        if (actual !== seq.current) return;
        setDatos(VACIO);
        showToast?.('Error cargando el catálogo', 'error');
      })
      .finally(() => {
        if (actual === seq.current) setLoading(false);
      });
  }, [tipo, q, page, conStock, filtros, showToast]);

  const toggle = useCallback((campo, valor) => {
    setFiltros((previos) => {
      const actuales = previos[campo] ?? [];
      const siguientes = actuales.includes(valor) ? actuales.filter((v) => v !== valor) : [...actuales, valor];
      const { [campo]: _fuera, ...resto } = previos;
      return siguientes.length ? { ...resto, [campo]: siguientes } : resto;
    });
    onCambioFiltro?.();
  }, [onCambioFiltro]);

  const setConStock = useCallback((on) => {
    setConStockState(on);
    onCambioFiltro?.();
  }, [onCambioFiltro]);

  const limpiar = useCallback(() => {
    setFiltros({});
    setConStockState(false);
    onCambioFiltro?.();
  }, [onCambioFiltro]);

  return { datos, loading, filtros, conStock, toggle, setConStock, limpiar };
}
