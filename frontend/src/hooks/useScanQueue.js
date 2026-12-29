import { useCallback, useRef, useState } from 'react';
import { mensajeError } from '../components/ventasFueraPdf/formato';

/** What a scanning place does, one at a time and in order: the scanner is faster than the answer, and none is lost.
 * `reread` reads again what is on the screen, and says whether it could. `owner`: what is being scanned, when the screen
 * can change to another; each one sees only its messages, also the ones that come late. */
export default function useScanQueue(reread, owner = null) {
  const [messages, setMessages] = useState([]);
  const box = useRef({ waiting: 0, queue: Promise.resolve() });

  /** A burst of scans shows every refusal and notice, and only the last success; the next one alone starts clean. */
  const say = useCallback((message) => {
    setMessages((shown) => [
      ...shown.filter((m) => m.owner !== owner || m.message.tone !== 'success'),
      { owner, message },
    ]);
  }, [owner]);

  const enqueue = useCallback(
    (task, failed, subject) => {
      const { current } = box;
      if (current.waiting === 0) setMessages([]);
      current.waiting += 1;
      current.queue = current.queue
        .then(task)
        .catch(async (err) => {
          if (err.response) {
            say({ tone: 'danger', title: failed, text: mensajeError(err, 'Probá de nuevo.') });
            return;
          }
          // No answer: it may have been saved. What there is now is what counts.
          const read = await reread();
          say({
            tone: 'danger',
            title: 'Se cortó la conexión',
            text: `${subject}: ${read ? 'fijate abajo cómo quedó antes de seguir.' : 'no sabemos si se guardó. Recargá la página antes de seguir.'}`,
          });
        })
        .finally(() => {
          current.waiting -= 1;
        });
      return current.queue;
    },
    [say, reread],
  );

  return { messages: messages.filter((m) => m.owner === owner).map(({ message }) => message), say, enqueue };
}
