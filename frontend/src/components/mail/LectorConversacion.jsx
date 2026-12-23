import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Paperclip, Reply, X } from 'lucide-react';
import api from '../../services/api';
import { useSSEChannel } from '../../hooks/useSSEChannel';
import MailCuerpo from './MailCuerpo';
import VincularMail from './VincularMail';
import CuentaTag from './CuentaTag';
import { fechaCorta, fechaMail, iniciales } from './formato';
import styles from './Mail.module.css';

const MAX_ABIERTOS = 10; // unread mail opened at once; the rest stays folded and unread

const cronologico = (a, b) => (a.fecha || '').localeCompare(b.fecha || '') || a.id - b.id;
const sinLeer = (m) => m.entrante && m.leido === false;
const conLeidos = (mails, ids) => mails.map((m) => (ids.has(m.id) ? { ...m, leido: true } : m));

/**
 * A whole conversation in the reader (odd/tasks/mail-conversaciones.md S3): its mail in date order, the read ones folded
 * to one line, the unread ones (or the newest) open. `mensajeId` is any mail of it. `enfocar` is 0, or a counter that
 * grows each time the user chooses that mail, so choosing the same one again opens it again. Only
 * the mail shown open is fetched, and so marked read: `onAbrir(id)` before, which may return `terminar(ok)`, and
 * `onLeido(id)` after. A new `version` brings what arrived, folded,
 * without touching what is open. The caller gives a new `key` per conversation.
 */
export default function LectorConversacion({
  mensajeId,
  enfocar,
  version,
  nombreCarpeta,
  puedeResponder,
  onResponder,
  onCerrar,
  onVinculado,
  onBajar,
  onAbrir,
  onLeido,
  onFoco,
}) {
  const [lista, setLista] = useState(null);
  const [abiertos, setAbiertos] = useState(() => new Set());
  const [contenidos, setContenidos] = useState({});
  const [error, setError] = useState(null);
  const iniciado = useRef(false);
  const pedidos = useRef(new Set()); // mail being fetched
  const leidos = useRef(new Set()); // read since the conversation was asked for: its answer may still say unread
  const raiz = useRef(null);
  const avisos = useRef({ onAbrir, onLeido }); // the caller's latest, without fetching again when they change
  useEffect(() => {
    avisos.current = { onAbrir, onLeido };
  }, [onAbrir, onLeido]);
  const [intento, setIntento] = useState(0); // "Reintentar"
  const [irA, setIrA] = useState(null); // the mail to bring into view once it is shown

  const marcarLeidos = useCallback((ids) => {
    ids.forEach((id) => leidos.current.add(id));
    setLista((l) => l && conLeidos(l, leidos.current));
  }, []);
  // Read in another tab or by someone else.
  useSSEChannel('mail:nuevo', (evento) => evento?.data?.hint === 'leido' && marcarLeidos(evento.data.ids || []));

  const cargar = useCallback(
    async (id) => {
      if (pedidos.current.has(id)) return;
      pedidos.current.add(id);
      const terminar = avisos.current.onAbrir(id);
      try {
        const { data } = await api.get(`/mail/mensajes/${id}`);
        setContenidos((c) => ({ ...c, [id]: data }));
        marcarLeidos([id]);
        avisos.current.onLeido(id);
        terminar?.(true);
      } catch {
        terminar?.(false);
        setError('No se pudo abrir el mail');
        setAbiertos((a) => new Set([...a].filter((x) => x !== id)));
      } finally {
        pedidos.current.delete(id);
      }
    },
    [marcarLeidos],
  );

  const abrir = useCallback(
    (ids) => {
      setError(null);
      setAbiertos((a) => new Set([...a, ...ids]));
      ids.forEach(cargar);
    },
    [cargar],
  );

  useEffect(() => {
    let vigente = true;
    leidos.current = new Set();
    api
      .get(`/mail/mensajes/${mensajeId}/conversacion`)
      .then(({ data }) => {
        if (!vigente) return;
        const mails = conLeidos([...data].sort(cronologico), leidos.current);
        setLista(mails);
        if (iniciado.current) return;
        iniciado.current = true;
        if (enfocar) return; // opened below
        const nuevos = mails.filter(sinLeer).slice(-MAX_ABIERTOS);
        const ids = (nuevos.length ? nuevos : mails.slice(-1)).map((m) => m.id);
        abrir(ids);
        setIrA(ids[0]);
      })
      .catch((e) => {
        if (!vigente) return;
        if (e?.response?.status === 404) onCerrar(); // deleted meanwhile
        else setError('No se pudo abrir la conversación');
      });
    return () => {
      vigente = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a chosen mail (`enfocar`) opens below, without a reload
  }, [mensajeId, version, intento, abrir]);

  useEffect(() => {
    if (!enfocar) return;
    abrir([mensajeId]);
    setIrA(mensajeId);
  }, [enfocar, mensajeId, abrir]);

  const listo = Boolean(lista) && (irA === null || Boolean(contenidos[irA]));
  useEffect(() => {
    if (!listo || irA === null) return;
    raiz.current?.querySelector(`[data-mail="${irA}"]`)?.scrollIntoView?.({ block: 'nearest' });
    setIrA(null);
  }, [listo, irA]);

  const alternar = (id) => {
    if (abiertos.has(id)) setAbiertos((a) => new Set([...a].filter((x) => x !== id)));
    // Marked unread since it was fetched: opening it reads it again.
    else if (contenidos[id] && !sinLeer(lista.find((m) => m.id === id))) setAbiertos((a) => new Set([...a, id]));
    else abrir([id]);
    onFoco(id);
  };

  const vinculado = (data) => {
    setContenidos((c) => ({ ...c, [data.id]: data }));
    onVinculado(data);
  };

  if (!lista)
    return error ? (
      <div role="alert" className={styles.conversacionError}>
        <p>{error}</p>
        <button
          type="button"
          className={styles.boton}
          onClick={() => {
            setError(null);
            setIntento((n) => n + 1);
          }}
        >
          Reintentar
        </button>{' '}
        <button type="button" className={styles.boton} aria-label="Cerrar mail" onClick={onCerrar}>
          Cerrar
        </button>
      </div>
    ) : null;
  const asunto = lista[0]?.asunto || '(sin asunto)';
  const vinculo = [...lista].reverse().find((m) => m.vinculo)?.vinculo || Object.values(contenidos).find((m) => m.vinculo)?.vinculo;
  const aVincular = [...lista].reverse().find((m) => m.contraparte);
  return (
    <article ref={raiz} className={styles.lector} aria-label={asunto}>
      <header className={styles.lectorCabecera}>
        <div className={`${styles.lectorTitulo} ${styles.conversacionTitulo}`}>
          <h2 className={styles.lectorAsunto}>
            {asunto} {lista.length > 1 && <span className={styles.conversacionCuenta}>{lista.length} mails</span>}
          </h2>
          <div className={styles.lectorAcciones}>
            {vinculo ? <CuentaTag vinculo={vinculo} /> : aVincular && <VincularMail mensaje={aVincular} onVinculado={vinculado} />}
            <button type="button" className={styles.botonIconoFantasma} aria-label="Cerrar mail" onClick={onCerrar}>
              <X size={16} />
            </button>
          </div>
        </div>
      </header>
      {error && (
        <div role="alert" className={styles.conversacionError}>
          {error}
        </div>
      )}
      {lista.map((m) => {
        const abierto = abiertos.has(m.id);
        const mail = contenidos[m.id];
        const de = m.de_nombre || m.de;
        const Flecha = abierto ? ChevronDown : ChevronRight;
        return (
          <section key={m.id} data-mail={m.id} className={styles.conversacionMail} aria-label={`${de}, ${fechaMail(m.fecha)}`}>
            <div className={styles.conversacionLinea}>
              <button
                type="button"
                aria-expanded={abierto}
                className={`${styles.conversacionPliegue} ${sinLeer(m) ? styles.conversacionNoLeido : ''}`}
                onClick={() => alternar(m.id)}
              >
                <Flecha size={14} aria-hidden="true" />
                <span className={styles.avatar} aria-hidden="true">
                  {iniciales(de)}
                </span>
                <span className={styles.conversacionDe}>{de}</span>
                <span className={styles.conversacionCarpeta}>{nombreCarpeta(m)}</span>
                <span className={styles.conversacionExtracto}>{abierto ? '' : m.extracto}</span>
                {!abierto && m.tiene_adjuntos && <Paperclip size={12} aria-label="Con adjuntos" />}
                {sinLeer(m) && <span className={styles.srOnly}>No leído</span>}
                <span className={styles.fecha}>{fechaCorta(m.fecha)}</span>
              </button>
              {abierto && mail && puedeResponder && (
                <button
                  type="button"
                  className={styles.boton}
                  onClick={() => {
                    onFoco(m.id);
                    onResponder(mail);
                  }}
                >
                  <Reply size={14} /> Responder
                </button>
              )}
            </div>
            {abierto && mail && (
              <>
                <div className={styles.conversacionRemite}>
                  <div className={styles.remiteLinea}>
                    De: {mail.de} · Para: {(mail.para || []).join(', ')}
                    {mail.cc?.length > 0 && ` · CC: ${mail.cc.join(', ')}`} · {fechaMail(mail.fecha)}
                  </div>
                  {mail.bcc?.length > 0 && <div className={styles.remiteOcultos}>CCO: {mail.bcc.join(', ')}</div>}
                </div>
                <MailCuerpo conCitado mensaje={mail} onBajar={(a) => onBajar(mail.id, a)} />
              </>
            )}
          </section>
        );
      })}
    </article>
  );
}
