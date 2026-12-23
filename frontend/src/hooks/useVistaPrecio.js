import { useState } from 'react';
import { useAuthStore } from '../store/authStore';
import { CON_IVA, MARKUP, VISTAS } from '../utils/ventaFueraPedido';

const leer = (clave) => {
  try {
    const guardada = localStorage.getItem(clave);
    return VISTAS.some((v) => v.value === guardada) ? guardada : CON_IVA;
  } catch {
    return CON_IVA;
  }
};

/** The way this user types prices, kept in the browser; with IVA until they choose, or if markups are not for them. */
export default function useVistaPrecio(verMarkup) {
  const usuario = useAuthStore((s) => s.user?.id);
  const clave = `ventaFuera.precio.${usuario ?? ''}`;
  const [vista, setVista] = useState(() => leer(clave));

  const elegir = (nueva) => {
    setVista(nueva);
    try {
      localStorage.setItem(clave, nueva);
    } catch {
      // Storage unavailable (private mode, quota): the choice lasts until the reload.
    }
  };

  return [vista === MARKUP && !verMarkup ? CON_IVA : vista, elegir];
}
