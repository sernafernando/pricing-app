import { useCallback, useEffect, useState } from 'react';
import api from '../../services/api';

const CADA_MS = 60_000;

/**
 * The WhatsApp lines this user may link and the state of each one's phone (`GET /whatsapp/vinculacion`), read again
 * every minute while the tab is visible. A failed read keeps what was shown: it never invents a notice.
 */
export function useLineasVinculables() {
  const [lineas, setLineas] = useState([]);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let vigente = true;
    const leer = () =>
      api
        .get('/whatsapp/vinculacion')
        .then(({ data }) => vigente && Array.isArray(data) && setLineas(data))
        .catch(() => {});
    leer();
    const reloj = setInterval(() => !document.hidden && leer(), CADA_MS);
    return () => {
      vigente = false;
      clearInterval(reloj);
    };
  }, [version]);

  return { lineas, releer: useCallback(() => setVersion((v) => v + 1), []) };
}
