import { useCallback, useEffect, useState } from 'react';

const UN_DIA = 24 * 60 * 60 * 1000;
const clave = (usuarioId) => `whatsapp-avisos-cerrados-${usuarioId}`;

function leer(usuarioId) {
  try {
    const guardado = JSON.parse(localStorage.getItem(clave(usuarioId)));
    return guardado && typeof guardado === 'object' ? guardado : {};
  } catch {
    return {}; // unreadable, or no storage: the notices show
  }
}

function guardar(usuarioId, cerrados) {
  try {
    localStorage.setItem(clave(usuarioId), JSON.stringify(cerrados));
  } catch {
    // no storage: closed until the page is loaded again
  }
}

/**
 * The notices this user closed in this browser, one per line. A closed one comes back when the line is linked and
 * drops again, when what it says changes (another state, or who can solve it), or after a day: a line down is not forgotten. That it was linked in between is only
 * known if this page was open.
 */
export function useAvisosCerrados(usuarioId, lineas) {
  const [cerrados, setCerrados] = useState(() => leer(usuarioId));

  useEffect(() => setCerrados(leer(usuarioId)), [usuarioId]);
  useEffect(() => {
    const conectadas = lineas.filter((l) => l.estado === 'conectada').map((l) => String(l.phone_id));
    if (!conectadas.some((id) => id in cerrados)) return;
    const quedan = Object.fromEntries(Object.entries(cerrados).filter(([id]) => !conectadas.includes(id)));
    guardar(usuarioId, quedan);
    setCerrados(quedan);
  }, [usuarioId, lineas, cerrados]);

  const cerrado = (l) => {
    const c = cerrados[l.phone_id];
    return c?.estado === l.estado && c.puede === l.puede && Date.now() - c.desde < UN_DIA;
  };
  const cerrar = useCallback(
    (l) => {
      const nuevos = { ...cerrados, [l.phone_id]: { estado: l.estado, puede: l.puede, desde: Date.now() } };
      guardar(usuarioId, nuevos);
      setCerrados(nuevos);
    },
    [usuarioId, cerrados],
  );
  return { cerrado, cerrar };
}
