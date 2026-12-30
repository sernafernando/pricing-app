import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../services/api';
import { allData } from './variables';

/**
 * The user's variables and the values already changed for whoever the text is for ({nombre}, an own one) or for the user
 * ({mi_nombre}). `url`: where those of one chat, or of one mail `address` ('': there is none yet), are kept. `system`:
 * the ones filled in by themselves, or a function that gets them from what `url` tells of whom it is for. Without the
 * server's answer the system's still work, and `read` says what is not known.
 */
export default function useVariables(url, system, address) {
  const place = address === '' ? '' : `${url} ${address ?? ''}`;
  const [variables, setVariables] = useState([]);
  const [myName, setMyName] = useState(null);
  const [read, setRead] = useState(null); // the variables. null: being read; false: they could not be
  const [here, setHere] = useState({ place: null }); // of one place: {place, read, saved: {key: value}, info}
  const changes = useRef(0); // a read that started before a change is old when it arrives
  const latest = useRef(place);
  useEffect(() => { latest.current = place; }, [place]);
  const reload = useCallback(
    () => {
      const before = changes.current;
      const old = () => changes.current !== before;
      return Promise.all([
        api.get('/text-variables').then(({ data }) => {
          setVariables(data?.variables ?? []);
          setRead(true);
          if (!old()) setMyName(data?.my_name ?? null);
        }).catch(() => setRead(false)),
        place && api.get(url, ...(address ? [{ params: { address } }] : [])).then(({ data }) => {
          if (latest.current !== place) return;
          const values = Object.fromEntries(Object.entries(data?.variables ?? {}).map(([id, value]) => [`v${id}`, value]));
          if (data?.nombre) values.nombre = data.nombre;
          setHere((h) => ({ place, read: true, saved: old() && h.place === place ? h.saved : values, info: data }));
        }).catch(() => {
          if (latest.current === place) setHere((h) => ({ saved: {}, ...(h.place === place ? h : {}), place, read: false }));
        }),
      ]);
    },
    [url, address, place],
  );
  useEffect(() => { reload(); }, [reload]);

  /** Keeps a changed value; null: back to the original. */
  const save = async (datum, value) => {
    changes.current += 1;
    if (datum.key === 'mi_nombre') {
      await api.put('/text-variables/my-name', { value });
      changes.current += 1;
      setMyName(value);
      return;
    }
    await api.put(url, { variable_id: datum.id ?? null, value }, ...(address ? [{ params: { address } }] : []));
    changes.current += 1;
    setHere((h) => {
      if (h.place !== place) return h; // it is for somebody else by now
      const saved = { ...h.saved, [datum.key]: value };
      if (value === null) delete saved[datum.key];
      return { ...h, saved };
    });
  };
  const isHere = here.place === place;
  const kept = (isHere && here.saved) || {};
  const saved = myName ? { ...kept, mi_nombre: myName } : kept;
  const known = typeof system === 'function' ? system((isHere && here.info) || {}) : system;
  return {
    place,
    variables,
    read: { variables: read, values: place ? (isHere ? here.read : null) : true },
    unread: read === false,
    system: known,
    data: allData(known, variables),
    saved,
    valueOf: ({ key, original }) => saved[key] ?? original,
    canSave: (datum) => Boolean(place) || datum.key === 'mi_nombre',
    save,
    reload,
  };
}
