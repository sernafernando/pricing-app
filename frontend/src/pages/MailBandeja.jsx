import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ArrowLeft, FileText, Inbox, Link2, Paperclip, PenLine, Reply, Search, Send } from 'lucide-react';
import api from '../services/api';
import VincularMail from '../components/mail/VincularMail';
import Redactar from '../components/mail/Redactar';
import { usePermisos } from '../contexts/PermisosContext';
import { useSSEChannel } from '../hooks/useSSEChannel';
import { sanitizeHtml } from '../utils/sanitizeHtml';
import styles from './MailBandeja.module.css';

const LIMITE = 50;
const CARPETAS = [
  { key: '', label: 'Todos' },
  { key: 'recibidos', label: 'Recibidos' },
  { key: 'enviados', label: 'Enviados' },
];
// Mail layout tags on top of the shared allowlist; images stay out (remote images track the reader).
const TAGS_MAIL = ['div', 'span', 'table', 'thead', 'tbody', 'tr', 'td', 'th', 'h1', 'h2', 'h3', 'h4', 'blockquote', 'pre', 'code', 'hr'];

const fecha = (iso) => (iso ? new Date(iso).toLocaleString('es-AR', { dateStyle: 'short', timeStyle: 'short' }) : '');
const etiquetaVinculo = (v) => (v ? `${v.tipo === 'cliente' ? 'Cliente' : 'Proveedor'}: ${v.nombre || `#${v.id}`}` : null);
const remitente = (m) => (m.entrante ? m.de_nombre || m.de : `Para: ${(m.para || []).join(', ')}`);

const asuntoRespuesta = (asunto) => (/^re:/i.test(asunto || '') ? asunto : `Re: ${asunto || ''}`.trim());

// CRM → Mail: the mail of the mailboxes assigned to me (mail.ver); with mail.escribir, write, reply and my drafts.
export default function MailBandeja() {
  const { tienePermiso } = usePermisos();
  const puedeEscribir = tienePermiso('mail.escribir');
  const [redactando, setRedactando] = useState(null); // the composer's initial values
  const [borradores, setBorradores] = useState(null); // my drafts, when that list is open
  const cierre = useRef(null); // the composer's close after a send
  useEffect(() => () => clearTimeout(cierre.current), []);
  const [buzones, setBuzones] = useState([]);
  const [filtros, setFiltros] = useState({ buzon_id: '', carpeta: '', q: '', vinculo: '' });
  const [searchParams] = useSearchParams();
  const pedido = searchParams.get('mensaje');
  const [pagina, setPagina] = useState({ total: 0, mensajes: [] });
  const [offset, setOffset] = useState(0);
  // Bumped when mail.sync stores mail or a read state changes (SSE), and after a send: the list reloads in place,
  // keeping the folder, the open mail and the scroll (owner 15/12: "no actualiza sola la sección").
  const [version, setVersion] = useState(0);
  useSSEChannel('mail:nuevo', () => setVersion((v) => v + 1));
  const [abierto, setAbierto] = useState(null);
  const [original, setOriginal] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    api
      .get('/mail/mis-buzones')
      .then(({ data }) => setBuzones(data || []))
      .catch(() => setError('No se pudieron cargar tus buzones'));
  }, []);

  useEffect(() => {
    const params = { offset, limit: LIMITE };
    if (filtros.buzon_id) params.buzon_id = Number(filtros.buzon_id);
    if (filtros.carpeta) params.carpeta = filtros.carpeta;
    if (filtros.q.trim()) params.q = filtros.q.trim();
    if (filtros.vinculo) params.vinculo = filtros.vinculo;
    const orden = ['buzon_id', 'carpeta', 'q', 'vinculo', 'offset', 'limit'];
    const ordenados = Object.fromEntries(orden.filter((k) => k in params).map((k) => [k, params[k]]));
    const t = setTimeout(() => {
      api
        .get('/mail/mensajes', { params: ordenados })
        .then(({ data }) => {
          setPagina(data);
          setError(null);
        })
        .catch(() => setError('No se pudo cargar el mail'));
    }, 250);
    return () => clearTimeout(t);
  }, [filtros, offset, version]);

  const filtrar = (cambio) => {
    setOffset(0);
    setFiltros((f) => ({ ...f, ...cambio }));
  };

  const abrir = async (id) => {
    setOriginal(false);
    try {
      const { data } = await api.get(`/mail/mensajes/${id}`);
      setAbierto(data);
      setError(null);
      // Opening it marks it read (the server gets its \Seen on the next sync): the list shows it without a reload.
      setPagina((p) => {
        const fila = p.mensajes.find((m) => m.id === id);
        if (!fila || fila.leido !== false) return p;
        return {
          ...p,
          no_leidos: Math.max(0, (p.no_leidos || 0) - (fila.entrante ? 1 : 0)),
          mensajes: p.mensajes.map((m) => (m.id === id ? { ...m, leido: true } : m)),
        };
      });
    } catch {
      setError('No se pudo abrir el mail');
    }
  };

  useEffect(() => {
    if (pedido) abrir(Number(pedido));
  }, [pedido]); // eslint-disable-line react-hooks/exhaustive-deps -- open the ficha's mail once per address

  const verBorradores = async () => {
    if (borradores) {
      setBorradores(null);
      return;
    }
    try {
      const { data } = await api.get('/mail/borradores');
      setBorradores(data);
    } catch {
      setError('No se pudieron cargar tus borradores');
    }
  };

  const vinculado = (data) => {
    setAbierto(data);
    setPagina((p) => ({
      ...p,
      mensajes: p.mensajes.map((m) => (m.contraparte === data.contraparte && !m.vinculo ? { ...m, vinculo: data.vinculo } : m)),
    }));
  };

  const bajar = async (adjunto) => {
    try {
      const { data } = await api.get(`/mail/mensajes/${abierto.id}/adjuntos/${adjunto.indice}`, { responseType: 'blob' });
      const url = URL.createObjectURL(data);
      const a = document.createElement('a');
      a.href = url;
      a.download = adjunto.nombre || `adjunto-${adjunto.indice}`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000); // some browsers start the download after click returns
    } catch {
      setError('No se pudo bajar el adjunto');
    }
  };

  return (
    <div className={styles.page}>
      <header className={styles.encabezado}>
        <h1 className={styles.titulo}>
          <Inbox size={20} /> Mail
        </h1>
        <div className={styles.controles}>
          <label className={styles.campo}>
            <span className={styles.oculto}>Buzón</span>
            <select
              aria-label="Buzón"
              className={styles.select}
              value={filtros.buzon_id}
              onChange={(e) => filtrar({ buzon_id: e.target.value })}
            >
              <option value="">Todos mis buzones</option>
              {buzones.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.direccion}
                </option>
              ))}
            </select>
          </label>
          <div className={styles.segmentos}>
            {CARPETAS.map((c) => (
              <button
                key={c.key}
                type="button"
                className={`${styles.segmento} ${filtros.carpeta === c.key ? styles.segmentoActivo : ''}`}
                onClick={() => filtrar({ carpeta: c.key })}
              >
                {c.label}
              </button>
            ))}
          </div>
          {pagina.no_leidos > 0 && <span className={styles.noLeidos}>{pagina.no_leidos} sin leer</span>}
          <button
            type="button"
            className={`${styles.segmento} ${filtros.vinculo ? styles.segmentoActivo : ''}`}
            aria-pressed={Boolean(filtros.vinculo)}
            onClick={() => filtrar({ vinculo: filtros.vinculo ? '' : 'sin_vincular' })}
          >
            Sin vincular
          </button>
          <button
            type="button"
            className={`${styles.segmento} ${borradores ? styles.segmentoActivo : ''}`}
            onClick={verBorradores}
          >
            Borradores
          </button>
          {puedeEscribir && (
            <>
              <button
                type="button"
                className={styles.boton}
                onClick={() => setRedactando({ buzon_id: filtros.buzon_id ? Number(filtros.buzon_id) : undefined })}
              >
                <PenLine size={14} /> Nuevo mail
              </button>
            </>
          )}
          <label className={styles.buscar}>
            <Search size={14} />
            <input
              aria-label="Buscar"
              className={styles.input}
              placeholder="Asunto o remitente"
              value={filtros.q}
              onChange={(e) => filtrar({ q: e.target.value })}
            />
          </label>
        </div>
      </header>

      {error && (
        <div className={styles.error} role="alert">
          {error}
        </div>
      )}

      {redactando && (
        <Redactar
          key={JSON.stringify(redactando)}
          buzones={buzones}
          inicial={redactando}
          puedeEnviar={puedeEscribir}
          onCerrar={() => setRedactando(null)}
          onEnviado={(data) => {
            setBorradores(null);
            setVersion((v) => v + 1); // the sent mail is already in Enviados
            // Stay open while it offers to mark the customer's unanswered WhatsApp chats.
            if (!data.whatsapp_sin_responder?.length) cierre.current = setTimeout(() => setRedactando(null), 1500);
          }}
        />
      )}

      {borradores && (
        <ul className={styles.lista} aria-label="Borradores">
          {borradores.map((b) => (
            <li key={b.id}>
              <button
                type="button"
                className={styles.fila}
                onClick={() => setRedactando({ ...b, borrador_id: b.id })}
              >
                <span className={styles.filaArriba}>
                  <FileText size={12} /> <span className={styles.remitente}>{(b.para || []).join(', ') || '(sin destinatario)'}</span>
                  {b.origen === 'mcp' && <span className={styles.chip}>IA</span>}
                </span>
                <span className={styles.asunto}>{b.asunto || '(sin asunto)'}</span>
              </button>
            </li>
          ))}
          {borradores.length === 0 && <li className={styles.vacio}>No tenés borradores.</li>}
        </ul>
      )}

      <div className={styles.cuerpo}>
        <ul className={`${styles.lista} ${abierto ? styles.listaConLector : ''}`}>
          {pagina.mensajes.map((m) => (
            <li key={m.id}>
              <button
                type="button"
                className={`${styles.fila} ${abierto?.id === m.id ? styles.filaActiva : ''} ${m.leido === false ? styles.noLeido : ''}`}
                data-leido={m.leido === false ? 'false' : 'true'}
                onClick={() => abrir(m.id)}
              >
                {m.leido === false && <span className={styles.srOnly}>No leído</span>}
                <span className={styles.filaArriba}>
                  {m.entrante ? <Inbox size={12} /> : <Send size={12} />}
                  <span className={styles.remitente}>{remitente(m)}</span>
                  <span className={styles.fecha}>{fecha(m.fecha)}</span>
                </span>
                <span className={styles.asunto}>
                  {m.asunto || '(sin asunto)'}
                  {m.tiene_adjuntos && <Paperclip size={12} />}
                </span>
                <span className={styles.extracto}>{m.extracto}</span>
                {m.vinculo && (
                  <span className={styles.chip}>
                    <Link2 size={10} /> {etiquetaVinculo(m.vinculo)}
                  </span>
                )}
              </button>
            </li>
          ))}
          {pagina.mensajes.length === 0 && <li className={styles.vacio}>No hay mails.</li>}
          {pagina.total > LIMITE && (
            <li className={styles.paginas}>
              <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - LIMITE))}>
                Anteriores
              </button>
              <span>
                {offset + 1}–{Math.min(offset + LIMITE, pagina.total)} de {pagina.total}
              </span>
              <button type="button" disabled={offset + LIMITE >= pagina.total} onClick={() => setOffset(offset + LIMITE)}>
                Siguientes
              </button>
            </li>
          )}
        </ul>

        {abierto && (
          <article className={styles.lector}>
            <button type="button" className={styles.volver} onClick={() => setAbierto(null)}>
              <ArrowLeft size={14} /> Volver
            </button>
            <h2 className={styles.lectorAsunto}>{abierto.asunto || '(sin asunto)'}</h2>
            <div className={styles.meta}>
              <div>
                De: {abierto.de_nombre ? `${abierto.de_nombre} <${abierto.de}>` : abierto.de}
              </div>
              <div>Para: {(abierto.para || []).join(', ')}</div>
              {abierto.cc?.length > 0 && <div>CC: {abierto.cc.join(', ')}</div>}
              <div>{fecha(abierto.fecha)}</div>
            </div>
            {puedeEscribir && (
              <button
                type="button"
                className={styles.boton}
                onClick={() =>
                  setRedactando({
                    buzon_id: abierto.buzon_id,
                    para: abierto.contraparte ? [abierto.contraparte] : [],
                    asunto: asuntoRespuesta(abierto.asunto),
                    en_respuesta_a: abierto.id,
                  })
                }
              >
                <Reply size={14} /> Responder
              </button>
            )}
            {abierto.vinculo ? (
              <span className={styles.chip}>
                <Link2 size={12} /> {etiquetaVinculo(abierto.vinculo)}
              </span>
            ) : (
              <VincularMail mensaje={abierto} onVinculado={vinculado} />
            )}
            {original && abierto.html ? (
              <div
                data-testid="mail-html"
                className={styles.html}
                // Third-party HTML: DOMPurify allowlist, no scripts, styles or images.
                dangerouslySetInnerHTML={{ __html: sanitizeHtml(abierto.html, { extraTags: TAGS_MAIL }) }}
              />
            ) : (
              <pre className={styles.texto}>{abierto.texto_visible || abierto.texto || ''}</pre>
            )}
            {(abierto.html || abierto.texto !== abierto.texto_visible) && (
              <button type="button" className={styles.boton} onClick={() => setOriginal(!original)}>
                {original ? 'Ver solo el texto nuevo' : 'Ver original'}
              </button>
            )}
            {abierto.adjuntos.length > 0 && (
              <div className={styles.adjuntos}>
                {abierto.adjuntos.map((a) => (
                  <button key={a.indice} type="button" className={styles.boton} onClick={() => bajar(a)}>
                    <Paperclip size={12} /> {a.nombre || `adjunto ${a.indice + 1}`}
                  </button>
                ))}
              </div>
            )}
            {abierto.hilo.length > 1 && (
              <div className={styles.hilo}>
                <h3>Conversación</h3>
                {abierto.hilo.map((h) => (
                  <button
                    key={h.id}
                    type="button"
                    className={`${styles.hiloFila} ${h.id === abierto.id ? styles.filaActiva : ''}`}
                    onClick={() => abrir(h.id)}
                  >
                    {h.entrante ? <Inbox size={12} /> : <Send size={12} />} <span>{h.asunto || '(sin asunto)'}</span>
                    <span className={styles.fecha}>{fecha(h.fecha)}</span>
                  </button>
                ))}
              </div>
            )}
          </article>
        )}
      </div>
    </div>
  );
}
