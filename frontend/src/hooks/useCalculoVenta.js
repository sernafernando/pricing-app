import { useCallback, useEffect, useRef, useState } from 'react';
import { mensajeError } from '../components/ventasFueraPdf/formato';
import api from '../services/api';
import { cuerpoDeLinea } from '../utils/ventaFueraPedido';

const ESPERA_MS = 300;
const NADA = { firma: '[]', data: null, porClave: new Map(), error: null };

/**
 * What the lines of a sale are worth, asked to the server a moment after the last change (`POST .../calcular`).
 *
 * - `data`: the last answer; `alDia`: it is of what is on screen now.
 * - `lineaDe(linea)`: its figures, or null while they are not of what the line has now.
 * - `calcular(pedido)`: asks now, with a price or markup for the whole order if given; `{data, claves}` in the order of
 *   the lines that could be sent. Rejects as the request does.
 */
export default function useCalculoVenta(lineas) {
  const enviadas = lineas.map((l) => [l.clave, cuerpoDeLinea(l)]).filter(([, cuerpo]) => cuerpo !== null);
  const firma = JSON.stringify(enviadas);
  const [estado, setEstado] = useState(NADA);
  const [intentos, setIntentos] = useState(0);
  const actual = useRef(firma);

  useEffect(() => {
    actual.current = firma;
  }, [firma]);

  const pedir = useCallback(async (texto, pedido = null) => {
    const pares = JSON.parse(texto);
    const { data } = await api.post('/ventas-fuera-pedidos/calcular', { lineas: pares.map(([, c]) => c), pedido });
    if (!pedido && actual.current === texto) {
      const porClave = new Map(pares.map(([clave, c], i) => [clave, { cuerpo: sinFijo(c), datos: data.lineas[i] }]));
      setEstado({ firma: texto, data, porClave, error: null });
    }
    return { data, claves: pares.map(([clave]) => clave) };
  }, []);

  useEffect(() => {
    if (firma === '[]') return undefined;
    const espera = setTimeout(() => {
      pedir(firma).catch((err) => {
        if (actual.current !== firma) return;
        setEstado((e) => ({ ...e, error: { firma, texto: mensajeError(err, 'No se pudieron calcular los importes.') } }));
      });
    }, ESPERA_MS);
    return () => clearTimeout(espera);
  }, [firma, pedir, intentos]);

  const vigente = firma === '[]' ? NADA : estado;
  return {
    data: vigente.data,
    alDia: vigente.firma === firma,
    error: vigente.error?.firma === firma ? vigente.error.texto : null,
    lineaDe: (linea) => {
      const guardada = vigente.porClave.get(linea.clave);
      return guardada && guardada.cuerpo === sinFijo(cuerpoDeLinea(linea)) ? guardada.datos : null;
    },
    calcular: (pedido) => pedir(firma, pedido),
    reintentar: () => setIntentos((n) => n + 1),
  };
}

/** Whether a line is fixed does not change what it is worth. */
const sinFijo = (cuerpo) => JSON.stringify({ ...cuerpo, fijo: undefined });
