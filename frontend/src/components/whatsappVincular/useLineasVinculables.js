import { useCallback, useEffect, useState } from 'react';
import api from '../../services/api';

const CADA_MS = 60_000;

/**
 * The WhatsApp lines this user may see to link and the state of each one's phone; `puede` says whether linking it can
 * start now (`GET /whatsapp/vinculacion`), read again
 * every minute while the tab is visible. A failed read keeps what was shown and sets `fallo`: it never invents a
 * notice.
 */
export function useLineasVinculables() {
  const [lineas, setLineas] = useState([]);
  const [fallo, setFallo] = useState(false);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let vigente = true;
    const leer = () =>
      api
        .get('/whatsapp/vinculacion')
        .then(({ data }) => {
          if (!vigente) return;
          if (Array.isArray(data)) setLineas(data);
          setFallo(false);
        })
        .catch(() => vigente && setFallo(true));
    leer();
    const reloj = setInterval(() => !document.hidden && leer(), CADA_MS);
    return () => {
      vigente = false;
      clearInterval(reloj);
    };
  }, [version]);

  return { lineas, fallo, releer: useCallback(() => setVersion((v) => v + 1), []) };
}
