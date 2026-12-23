import { useCallback, useEffect, useRef, useState } from 'react';
import api from '../../services/api';
import { useSSEChannel } from '../../hooks/useSSEChannel';

export const CHANNEL = 'document-messages:changed';

/** What was read over what is on the screen, or null when something may be missing in between. */
function over(previous, read) {
  const end = read.at(-1)?.id;
  if (!previous.messages?.some(({ id }) => id <= end) || !(previous.messages[0].id >= end)) return null;
  return { ...previous, messages: [...read, ...previous.messages.filter(({ id }) => id < end)] };
}

/** Messages and history of a document, newest first, and what is done with them. `version` changes when the document
 * was saved: its history has something new. */
export function useDocumentMessages(kind, documentId, version) {
  const url = `/document-messages/${kind}/${documentId}`;
  const [state, setState] = useState({ messages: null, hasMore: false, error: false });
  const people = useRef(null);
  const [peopleList, setPeopleList] = useState(null);
  const last = useRef(0);
  const oldest = useRef(Infinity); // of the messages on the screen

  const refresh = useCallback(async () => {
    last.current += 1;
    const turn = last.current;
    const messages = [];
    try {
      const { data } = await api.get(url);
      if (turn !== last.current) return;
      messages.push(...data.messages);
      let hasMore = data.has_more;
      setState((previous) => over(previous, messages.slice()) ?? previous); // at once, before the older ones
      // The older ones on the screen are read again too: they may have been edited, and nothing is left in between.
      while (hasMore && messages.at(-1).id > oldest.current) {
        const page = (await api.get(url, { params: { before_id: messages.at(-1).id } })).data;
        if (turn !== last.current) return;
        messages.push(...page.messages);
        hasMore = page.has_more;
      }
      oldest.current = messages.at(-1)?.id ?? Infinity;
      setState({ messages, hasMore, error: false });
    } catch {
      if (turn !== last.current) return;
      const read = messages.slice();
      setState((previous) => {
        if (read.length === 0) return { ...previous, error: true };
        return { ...(over(previous, read) ?? { messages: read, hasMore: true }), error: true };
      });
    }
  }, [url]);

  useEffect(() => {
    refresh();
  }, [refresh, version]);

  useSSEChannel(
    CHANNEL,
    (event) => {
      if (event?.data?.document_kind === kind && event.data.document_id === documentId) refresh();
    },
    { onOpen: refresh },
  );

  const loadOlder = async () => {
    const { data } = await api.get(url, { params: { before_id: state.messages.at(-1).id } });
    oldest.current = Math.min(oldest.current, data.messages.at(-1)?.id ?? Infinity);
    setState((previous) => {
      const known = new Set(previous.messages.map((message) => message.id));
      const older = data.messages.filter((message) => !known.has(message.id));
      return { ...previous, messages: [...previous.messages, ...older], hasMore: data.has_more };
    });
  };

  /** Asked once, when somebody types an `@`; after a failure it is asked again. */
  const loadPeople = useCallback(() => {
    people.current ??= api.get(`${url}/people`).then(
      ({ data }) => {
        setPeopleList(data);
        return data;
      },
      (error) => {
        people.current = null;
        throw error;
      },
    );
    return people.current;
  }, [url]);

  const put = (saved) =>
    setState((previous) => {
      const messages = previous.messages ?? [];
      const known = messages.some((message) => message.id === saved.id);
      return {
        ...previous,
        messages: known ? messages.map((message) => (message.id === saved.id ? saved : message)) : [saved, ...messages],
      };
    });

  const post = async (body, mentions, files) => {
    const form = new FormData();
    form.append('body', body);
    mentions.forEach((id) => form.append('mentions', id));
    files.forEach((file) => form.append('files', file));
    put((await api.post(url, form, { headers: { 'Content-Type': 'multipart/form-data' } })).data);
  };
  const edit = async (id, body, mentions) => put((await api.patch(`/document-messages/${id}`, { body, mentions })).data);
  const remove = async (id) => put((await api.delete(`/document-messages/${id}`)).data);

  return { ...state, people: peopleList, refresh, loadOlder, loadPeople, post, edit, remove };
}
