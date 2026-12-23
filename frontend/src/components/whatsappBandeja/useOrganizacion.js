import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../services/api';
import { intercambio, ordenarCarpetas, ordenarEtiquetas } from './organizacion';

/**
 * My WhatsApp folders and the flags I see (global ones, then mine), with their changes (handoffs/whatsapp-carpetas-plan
 * §Frontend contract). `disponible` is false until both lists arrive, and stays false if the first read fails: the
 * inbox then works as before folders, without the rail or the flag filter. A later read that fails keeps the last
 * good lists. Each change returns a promise that settles only once the lists were read again (so a second click never
 * works on a stale order); a refused one rejects with the API error for the caller to show.
 */
export function useOrganizacion() {
  const [carpetas, setCarpetas] = useState([]);
  const [etiquetas, setEtiquetas] = useState([]);
  const [disponible, setDisponible] = useState(false);
  const lectura = useRef(0); // only the latest read writes the lists
  const montado = useRef(true);

  // Never rejects. Inside `then`: whatever fails, even before a request leaves, lands in `catch`.
  const recargar = useCallback(() => {
    const esta = ++lectura.current;
    return Promise.resolve()
      .then(() => Promise.all([api.get('/whatsapp/carpetas'), api.get('/whatsapp/etiquetas')]))
      .then(([c, e]) => {
        if (!montado.current || esta !== lectura.current) return;
        if (!Array.isArray(c.data) || !Array.isArray(e.data)) return;
        setCarpetas(ordenarCarpetas(c.data));
        setEtiquetas(ordenarEtiquetas(e.data));
        setDisponible(true);
      })
      .catch(() => {}); // the first read failing leaves `disponible` false; a later one keeps the last lists
  }, []);

  useEffect(() => {
    montado.current = true;
    recargar();
    return () => {
      montado.current = false;
    };
  }, [recargar]);

  // Every change reloads both lists, whether it went through or not, and settles after that read.
  const cambio = useCallback((pedido) => pedido.finally(recargar), [recargar]);

  const crearCarpeta = useCallback((nombre) => cambio(api.post('/whatsapp/carpetas', { nombre })), [cambio]);
  const renombrarCarpeta = useCallback((id, nombre) => cambio(api.put(`/whatsapp/carpetas/${id}`, { nombre })), [cambio]);
  const borrarCarpeta = useCallback((id) => cambio(api.delete(`/whatsapp/carpetas/${id}`)), [cambio]);
  const moverCarpeta = useCallback(
    (id, paso) =>
      cambio(
        Promise.all(intercambio(carpetas, id, paso).map((c) => api.put(`/whatsapp/carpetas/${c.id}`, { orden: c.orden }))),
      ),
    [cambio, carpetas],
  );

  const crearEtiqueta = useCallback(
    (nombre, color, global) => cambio(api.post('/whatsapp/etiquetas', { nombre, color, global })),
    [cambio],
  );
  const editarEtiqueta = useCallback((id, datos) => cambio(api.put(`/whatsapp/etiquetas/${id}`, datos)), [cambio]);
  const borrarEtiqueta = useCallback((id) => cambio(api.delete(`/whatsapp/etiquetas/${id}`)), [cambio]);

  return {
    carpetas,
    etiquetas,
    disponible,
    recargar,
    crearCarpeta,
    renombrarCarpeta,
    borrarCarpeta,
    moverCarpeta,
    crearEtiqueta,
    editarEtiqueta,
    borrarEtiqueta,
  };
}
