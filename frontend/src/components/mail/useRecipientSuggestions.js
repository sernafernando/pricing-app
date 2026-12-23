import { useEffect, useState } from 'react';
import { useDebounce } from '../../hooks/useDebounce';
import api from '../../services/api';

const PAUSE_MS = 200;
const MIN_LETTERS = 2; // the API's own minimum
const MAX_LETTERS = 100;

// Addresses the server suggests for what is being typed in Para / CC / CCO: [{direccion, nombre, empresa, tipo}]. A
// failure suggests nothing: typing the address always works.
export default function useRecipientSuggestions(text) {
  const typed = text.trim();
  const q = useDebounce(typed, PAUSE_MS);
  const [answer, setAnswer] = useState({ q: '', items: [] });

  useEffect(() => {
    if (q.length < MIN_LETTERS || q.length > MAX_LETTERS) return undefined;
    let current = true; // a slow answer to an earlier text must not replace a newer one
    api
      .get('/mail/sugerencias', { params: { q } })
      .then(({ data }) => current && setAnswer({ q, items: Array.isArray(data) ? data : [] }))
      .catch(() => current && setAnswer({ q, items: [] }));
    return () => {
      current = false;
    };
  }, [q]);

  // While the next answer comes the last one stays, only if it was about the beginning of this same text.
  return answer.q && typed.startsWith(answer.q) ? answer.items : [];
}
