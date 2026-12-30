import { create } from 'zustand';
import { draftOf } from '../components/textVariables/filledText';
import onAnotherUser from './onAnotherUser';

// What is being written in each WhatsApp chat, so changing chat, minimizing the floating window or going to the full
// inbox loses nothing. Only in memory, never on the disk. A send lives here too: it may end with its chat closed.

export const emptyDraft = {
  draft: draftOf(''), // the text and its variables (`useFilledText`)
  typed: {},
  file: null,
  quote: null, // the message being answered
  attempt: null, // {id, citaId, archivo}: "Reintentar" repeats the same one
  sending: null, // the id of the attempt on its way: nothing else is sent meanwhile
  progress: null,
  status: null, // null | enviando | enviado | error
  notice: null,
  canRetry: false,
  question: null, // the other seller's name while asking whether to write to their customer
};

export const useChatDrafts = create((set, get) => ({
  chats: {}, // {chat_id: what changed of `emptyDraft`}
  of: (chatId) => get().chats[chatId] ?? emptyDraft,
  /** `change`: the fields that change, or a function of the current ones. */
  change: (chatId, change) =>
    set(({ chats }) => {
      const now = chats[chatId] ?? emptyDraft;
      return { chats: { ...chats, [chatId]: { ...now, ...(typeof change === 'function' ? change(now) : change) } } };
    }),
  /** What a send has to say, only while it is still that chat's: false if it is not (the session changed). */
  report: (chatId, attemptId, change) => {
    if (get().of(chatId).sending !== attemptId) return false;
    get().change(chatId, change);
    return true;
  },
}));

export const hasUnsent = ({ chats }) => Object.values(chats).some((c) => c.draft.text.trim() || c.file);

onAnotherUser(() => useChatDrafts.setState({ chats: {} }));
