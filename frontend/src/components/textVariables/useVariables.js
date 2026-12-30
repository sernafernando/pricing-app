import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../services/api';
import { allData } from './variables';

/** `saved` with what was changed here over it. */
const withWritten = (saved, written = {}) =>
  Object.fromEntries(Object.entries({ ...saved, ...written }).filter(([, value]) => value !== null));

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
  // A read that started before a change is old when it arrives: what was changed here goes over what it brings.
  const changes = useRef({ names: 0, values: 0, written: {} }); // written: {place: {key: value, or null: the original}}
  const reads = useRef({ asked: 0, answered: 0 }); // of the values: an answer older than the last one is not looked at
  const latest = useRef(place);
  useEffect(() => { latest.current = place; }, [place]);
  const reload = useCallback(
    () => {
      const { names, values: before } = changes.current;
      reads.current.asked += 1;
      const turn = reads.current.asked;
      return Promise.all([
        api.get('/text-variables').then(({ data }) => {
          setVariables(data?.variables ?? []);
          setRead(true);
          if (changes.current.names === names) setMyName(data?.my_name ?? null);
        }).catch(() => setRead(false)),
        place && api.get(url, ...(address ? [{ params: { address } }] : [])).then(({ data }) => {
          if (latest.current !== place || turn < reads.current.answered) return;
          reads.current.answered = turn;
          const values = Object.fromEntries(Object.entries(data?.variables ?? {}).map(([id, value]) => [`v${id}`, value]));
          if (data?.nombre) values.nombre = data.nombre;
          if (changes.current.values === before) delete changes.current.written[place];
          setHere({ place, read: true, saved: withWritten(values, changes.current.written[place]), info: data });
        }).catch(() => {
          if (latest.current === place && turn > reads.current.answered) setHere((h) => ({ saved: withWritten({}, changes.current.written[place]), ...(h.place === place ? h : {}), place, read: false }));
        }),
      ]);
    },
    [url, address, place],
  );
  useEffect(() => { reload(); }, [reload]);

  /** Keeps a changed value; null: back to the original. */
  const save = async (datum, value) => {
    if (datum.key === 'mi_nombre') {
      changes.current.names += 1;
      await api.put('/text-variables/my-name', { value });
      changes.current.names += 1;
      setMyName(value);
      return;
    }
    changes.current.values += 1;
    await api.put(url, { variable_id: datum.id ?? null, value }, ...(address ? [{ params: { address } }] : []));
    changes.current.values += 1;
    const written = { ...changes.current.written[place], [datum.key]: value };
    changes.current.written[place] = written;
    if (latest.current !== place) return; // it is for somebody else by now
    setHere((h) => (h.place === place ? { ...h, saved: withWritten(h.saved, written) } : { place, read: null, saved: withWritten({}, written) }));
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
