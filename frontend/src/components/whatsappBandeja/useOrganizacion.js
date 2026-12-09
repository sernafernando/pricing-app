import { useCallback, useEffect, useState } from 'react';
import api from '../../services/api';
import { intercambio, ordenarCarpetas, ordenarEtiquetas } from './organizacion';

/**
 * My WhatsApp folders and the flags I see (global ones, then mine), with their changes (handoffs/whatsapp-carpetas-plan
 * §Frontend contract). `disponible` is false until both lists arrive, and stays false if either fails: the inbox then
 * works as before folders, without the rail or the flag filter. Each change returns a promise; a refused one rejects
 * with the API error for the caller to show, and the lists are reloaded so the screen never keeps a stale guess.
 */
export function useOrganizacion() {
  const [carpetas, setCarpetas] = useState([]);
  const [etiquetas, setEtiquetas] = useState([]);
  const [disponible, setDisponible] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let vigente = true;
    // Inside `then`: whatever fails, even before a request leaves, lands in `catch` and the inbox goes on without them.
    Promise.resolve()
      .then(() => Promise.all([api.get('/whatsapp/carpetas'), api.get('/whatsapp/etiquetas')]))
      .then(([c, e]) => {
        if (!vigente) return;
        const ok = Array.isArray(c.data) && Array.isArray(e.data);
        setDisponible(ok);
        if (ok) {
          setCarpetas(ordenarCarpetas(c.data));
          setEtiquetas(ordenarEtiquetas(e.data));
        }
      })
      .catch(() => vigente && setDisponible(false));
    return () => {
      vigente = false;
    };
  }, [version]);

  const recargar = useCallback(() => setVersion((n) => n + 1), []);

  // Every change reloads both lists, whether it went through or not.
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
