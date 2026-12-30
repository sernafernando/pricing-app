import { useCallback, useEffect, useState } from 'react';
import api from '../../services/api';
import { allData, systemData } from './variables';

/**
 * The user's variables and the values already changed for a chat ({nombre}, an own one) or for the user ({mi_nombre}).
 * `chat`: see `systemData`. Without the server's answer the system's still work.
 */
export default function useVariables(chatId, chat) {
  const [variables, setVariables] = useState([]);
  const [myName, setMyName] = useState(null);
  const [saved, setSaved] = useState({}); // {key: value} of this chat
  const reload = useCallback(
    () =>
      Promise.all([
        api.get('/text-variables').then(({ data }) => {
          setVariables(data?.variables ?? []);
          setMyName(data?.my_name ?? null);
        }),
        api.get(`/whatsapp/chats/${chatId}/text-values`).then(({ data }) => {
          const values = Object.fromEntries(Object.entries(data?.variables ?? {}).map(([id, value]) => [`v${id}`, value]));
          setSaved(data?.nombre ? { ...values, nombre: data.nombre } : values);
        }),
      ]).catch(() => {}),
    [chatId],
  );
  useEffect(() => { reload(); }, [reload]);

  /** Keeps a changed value; null: back to the original. */
  const save = async (datum, value) => {
    if (datum.key === 'mi_nombre') {
      await api.put('/text-variables/my-name', { value });
      setMyName(value);
      return;
    }
    await api.put(`/whatsapp/chats/${chatId}/text-values`, { variable_id: datum.id ?? null, value });
    setSaved((values) => {
      const next = { ...values, [datum.key]: value };
      if (value === null) delete next[datum.key];
      return next;
    });
  };
  const system = systemData(chat);
  const values = myName ? { ...saved, mi_nombre: myName } : saved;
  return { variables, system, data: allData(system, variables), saved: values, valueOf: ({ key, original }) => values[key] ?? original, save, reload };
}
