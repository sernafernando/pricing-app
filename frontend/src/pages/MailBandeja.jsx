import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import {
  ChevronLeft,
  ChevronRight,
  FileSignature,
  FileText,
  Inbox,
  Mail,
  Mails,
  Paperclip,
  PenLine,
  Search,
  Send,
  Unlink,
} from 'lucide-react';
import api from '../services/api';
import AccionesMasivas from '../components/mail/AccionesMasivas';
import ArbolCarpetas from '../components/mail/ArbolCarpetas';
import LectorConversacion from '../components/mail/LectorConversacion';
import ListaConversaciones from '../components/mail/ListaConversaciones';
import MailLector from '../components/mail/MailLector';
import PanelLector from '../components/mail/PanelLector';
import { claveDe, conLeidos, filasDe } from '../components/mail/conversaciones';
import { fechaCorta } from '../components/mail/formato';
import { downloadAttachment } from '../components/mail/downloadAttachment';
import CuentaTag from '../components/mail/CuentaTag';
import FirmaForm from '../components/mail/FirmaForm';
import ModalTesla from '../components/ModalTesla';
import { useAuthStore } from '../store/authStore';
import { useMailComposeStore } from '../store/mailComposeStore';
import { usePermisos } from '../contexts/PermisosContext';
import { useMailUnread } from '../hooks/useMailUnread';
import { useResync } from '../hooks/useResync';
import { useSSEChannel } from '../hooks/useSSEChannel';
import styles from './MailBandeja.module.css';

const LIMITE = 50;
const CARPETAS = [
  { key: '', label: 'Todos', Icono: Mails },
  { key: 'recibidos', label: 'Recibidos', Icono: Inbox },
  { key: 'enviados', label: 'Enviados', Icono: Send },
];

const remitente = (m) => (m.entrante ? m.de_nombre || m.de : `Para: ${(m.para || []).join(', ')}`);

// The list's filters as API params, in a fixed order; also what "select every mail of this filter" sends.
const parametros = (filtros) => {
  const params = {};
  if (filtros.buzon_id) params.buzon_id = Number(filtros.buzon_id);
  if (filtros.carpeta) params.carpeta = filtros.carpeta;
  if (filtros.carpeta_servidor) params.carpeta_servidor = filtros.carpeta_servidor;
  if (filtros.q.trim()) params.q = filtros.q.trim();
  if (filtros.vinculo) params.vinculo = filtros.vinculo;
  if (filtros.no_leidos) params.no_leidos = true;
  return params;
};

const asuntoRespuesta = (asunto) => (/^re:/i.test(asunto || '') ? asunto : `Re: ${asunto || ''}`.trim());

// CRM → Mail: the mail of the mailboxes assigned to me (mail.ver); with mail.escribir, write, reply and my drafts.
// Three panes (owner 15/12, direction A): folders with the unread count, the list, and the open mail; the composer
// is the floating window App keeps over every page (ComposeWindow), so the original stays readable.
export default function MailBandeja() {
  const { tienePermiso } = usePermisos();
  const puedeEscribir = tienePermiso('mail.escribir');
  const compose = useMailComposeStore((state) => state.open);
  const setMailboxes = useMailComposeStore((state) => state.setMailboxes);
  const savedDrafts = useMailComposeStore((state) => state.saves);
  const [editandoFirma, setEditandoFirma] = useState(false); // "Mi firma": every mail user edits their own
  const yo = useAuthStore((state) => state.user);
  const [borradores, setBorradores] = useState(null); // my drafts, when that list is open
  const [buzones, setBuzones] = useState([]);
  const [searchParams] = useSearchParams();
  const { key: visita } = useLocation(); // another one each time a link is followed, the same address included
  // `?filtro=no_leidos` (Inicio → Mis pendientes): open on the unread received mail; read once, like `?mensaje=`.
  const [filtros, setFiltros] = useState(() => {
    const sinLeer = searchParams.get('filtro') === 'no_leidos';
    return { buzon_id: '', carpeta: sinLeer ? 'recibidos' : '', carpeta_servidor: '', q: '', vinculo: '', no_leidos: sinLeer };
  });
  const pedido = searchParams.get('mensaje');
  const [pagina, setPagina] = useState({ total: 0, mensajes: [] });
  const [offset, setOffset] = useState(0);
  // Bumped when mail.sync stores mail or a read state changes (SSE), and after a send: the list reloads in place,
  // keeping the folder, the open mail and the scroll (owner 15/12: "no actualiza sola la sección").
  const [version, setVersion] = useState(0);
  // Every folder of my mailboxes and every unread circle (mail-todas-las-carpetas S2), shared with the rest of the app.
  const conteo = useMailUnread();
  const leidosRef = useRef(new Set()); // read since the last list request: its answer may still say unread
  const marcarLeidos = (ids) => {
    ids.forEach((id) => leidosRef.current.add(id));
    setPagina((p) => conLeidos(p, new Set(ids)));
  };
  // Back from a hidden tab or a lost channel: list and circles together.
  const ponerseAlDia = useResync(() => setVersion((v) => v + 1));
  const alLlegar = (evento) => {
    if (evento?.data?.hint === 'leido') {
      // Someone (or my other tab) read a mail: its row, never the whole list.
      marcarLeidos(evento.data.ids || []);
    } else setVersion((v) => v + 1);
  };
  useSSEChannel('mail:nuevo', alLlegar, { onOpen: ponerseAlDia });
  // Sent from the floating window: the mail is already in Enviados.
  const { pedir } = conteo;
  useEffect(
    () =>
      useMailComposeStore.subscribe((now, before) => {
        if (now.changes <= before.changes) return;
        setBorradores(null);
        setVersion((v) => v + 1);
        pedir();
      }),
    [pedir],
  );
  const [abierto, setAbierto] = useState(null);
  // "Agrupar por conversación" (odd/tasks/mail-conversaciones.md S5): each user's own choice, off until they tick it.
  const [agrupar, setAgrupar] = useState(false);
  const [cambiando, setCambiando] = useState(false);
  const [conversacion, setConversacion] = useState(null); // open in the reader: {llave, mensajeId, enfocar, foco}
  const [errorVista, setErrorVista] = useState(null); // apart from `error`, which every load clears
  const [irA, setIrA] = useState(null); // {id, agrupar}: the mail to bring into view after switching
  const eligioVista = useRef(false); // ticked or unticked already: the saved choice, still on its way, no longer counts
  const cargas = useRef(0);
  const columna = useRef(null);
  // What the lists said of each mail: {clave (grouped only), enviado, buzon_id}, for a selection across pages.
  const [conocidos, setConocidos] = useState(() => new Map());
  useEffect(() => {
    api
      .get('/mail/preferencias')
      .then(({ data }) => data?.agrupar === true && !eligioVista.current && setAgrupar(true))
      .catch(() => {}); // the plain list, as always
  }, []);
  const [error, setError] = useState(null);

  useEffect(() => {
    api
      .get('/mail/mis-buzones')
      .then(({ data }) => {
        setBuzones(data || []);
        setMailboxes(data || []);
      })
      .catch(() => setError('No se pudieron cargar tus buzones'));
  }, [setMailboxes]);

  useEffect(() => {
    const ordenados = { ...parametros(filtros), offset, limit: LIMITE };
    let vigente = true; // a slow answer to earlier filters, or for the other view, must not replace this list
    const t = setTimeout(() => {
      leidosRef.current = new Set();
      api
        .get(agrupar ? '/mail/conversaciones' : '/mail/mensajes', { params: ordenados })
        .then(({ data }) => {
          if (!vigente) return;
          cargas.current += 1;
          setPagina(
            conLeidos(agrupar ? { mensajes: [], ...data, carga: cargas.current, vista: JSON.stringify(ordenados) } : data, leidosRef.current),
          );
          setConocidos((antes) => {
            const c = new Map(antes);
            for (const x of data.conversaciones || [])
              for (const id of x.ids) c.set(id, { clave: claveDe(x), enviado: x.ids_enviados.includes(id), buzon_id: x.buzon_id });
            for (const m of data.mensajes || []) c.set(m.id, { ...c.get(m.id), enviado: !m.entrante, buzon_id: m.buzon_id });
            return c;
          });
          setError(null);
        })
        .catch(() => vigente && setError('No se pudo cargar el mail'));
    }, 250);
    return () => {
      vigente = false;
      clearTimeout(t);
    };
  }, [filtros, offset, version, agrupar]);

  // The list on screen is the one loaded, which may still be the other view's for a moment.
  const agrupada = Boolean(pagina.conversaciones);
  useLayoutEffect(() => {
    if (!irA || irA.agrupar !== agrupada) return;
    const ul = columna.current?.querySelector('ul');
    const fila = [...(ul?.querySelectorAll('li[data-ids]') || [])].find((li) => li.dataset.ids.split(' ').includes(String(irA.id)));
    if (fila) ul.scrollTop += fila.getBoundingClientRect().top - ul.getBoundingClientRect().top;
    setIrA(null);
  }, [pagina, agrupada, irA]);

  // Bulk actions (mail-acciones-masivas S1): the selected mail ids; a filter change starts over.
  const [seleccion, setSeleccion] = useState(() => new Set());
  const puedeVincular = tienePermiso('clientes.editar_contacto');
  const alternar = (id) =>
    setSeleccion((s) => {
      const nueva = new Set(s);
      if (nueva.has(id)) nueva.delete(id);
      else nueva.add(id);
      return nueva;
    });
  const seleccionar = (ids, marcar) =>
    setSeleccion((s) => {
      const nueva = new Set(s);
      ids.forEach((id) => (marcar ? nueva.add(id) : nueva.delete(id)));
      return nueva;
    });
  const idsPagina = agrupada ? pagina.conversaciones.flatMap((c) => c.ids) : pagina.mensajes.map((m) => m.id);
  const paginaEntera = idsPagina.length > 0 && idsPagina.every((id) => seleccion.has(id));
  const [delFiltro, setDelFiltro] = useState(null); // the last "select the whole filter": good while nothing else is ticked
  const todoElFiltro = delFiltro?.ids === seleccion ? delFiltro : null;
  const faltanDelFiltro = agrupada
    ? pagina.total > pagina.conversaciones.length && !todoElFiltro
    : pagina.total > idsPagina.length && seleccion.size < pagina.total;
  const seleccionados = agrupada ? [...seleccion].map((id) => conocidos.get(id)) : [];
  // Of how many conversations the ticked mail is; null when some of it was ticked where that is not known.
  const conversacionesElegidas = () => {
    if (todoElFiltro) return todoElFiltro.conversaciones;
    return seleccionados.every((m) => m?.clave) ? new Set(seleccionados.map((m) => m.clave)).size : null;
  };
  const seleccionarFiltro = async () => {
    try {
      const { data } = await api.get(agrupada ? '/mail/seleccion-conversaciones' : '/mail/seleccion', { params: parametros(filtros) });
      const ids = new Set(data.ids);
      setSeleccion(ids);
      if (!agrupada) return;
      setDelFiltro({ ids, conversaciones: data.conversaciones });
      const enviados = new Set(data.ids_enviados);
      setConocidos((antes) => {
        const c = new Map(antes);
        for (const id of data.ids) c.set(id, { ...c.get(id), enviado: enviados.has(id) });
        return c;
      });
    } catch {
      setError('No se pudo seleccionar todo el filtro');
    }
  };
  // Moving needs one mailbox: the filtered one, the only one, or the one of every selected mail on this page.
  const buzonUnico = (() => {
    if (filtros.buzon_id) return Number(filtros.buzon_id);
    if (buzones.length === 1) return buzones[0].id;
    if (agrupada) {
      const suyos = new Set(seleccionados.map((m) => m?.buzon_id));
      return suyos.size === 1 ? [...suyos][0] || null : null;
    }
    const deSeleccion = pagina.mensajes.filter((m) => seleccion.has(m.id));
    const distintos = new Set(deSeleccion.map((m) => m.buzon_id));
    return deSeleccion.length === seleccion.size && distintos.size === 1 ? [...distintos][0] : null;
  })();

  const filtrar = (cambio) => {
    setSeleccion(new Set());
    setOffset(0);
    setBorradores(null);
    setFiltros((f) => ({ ...f, ...cambio }));
  };

  // A bulk action's change in the unread circles, before the server answers.
  const anticiparAccion = (url, { ids, leido, carpeta }) =>
    conteo.anticipar(
      filasDe(pagina).filter((m) => ids.includes(m.id)),
      { leido, carpeta, borrar: url.endsWith('/borrar') },
    );

  // Opening a mail reads it: the circles change at once. Null when it was read already.
  const anticiparLectura = (id) => {
    const fila = filasDe(pagina).find((m) => m.id === id);
    return fila?.leido === true ? null : conteo.anticipar(fila ? [fila] : [], { leido: true });
  };

  const abrir = async (id) => {
    const terminar = anticiparLectura(id);
    try {
      const { data } = await api.get(`/mail/mensajes/${id}`);
      setAbierto(data);
      setConversacion(null); // grouped, its conversation replaces the one open
      setError(null);
      // Opening it marks it read (the server gets its \Seen on the next sync): the list shows it without a reload.
      marcarLeidos([id]);
      terminar?.(true);
    } catch {
      terminar?.(false);
      setError('No se pudo abrir el mail');
    }
  };

  useEffect(() => {
    if (pedido) abrir(Number(pedido));
  }, [pedido, visita]); // open the mail the link names, each time it is followed

  // Grouped: the reader holds the whole conversation. A mail opened before the switch (or by its address) opens there.
  const leyendo =
    conversacion || (agrupar && abierto ? { llave: `mail-${abierto.id}`, mensajeId: abierto.id, enfocar: 1, foco: abierto.id } : null);
  const deLaPagina = (id) => pagina.conversaciones?.find((c) => c.ids.includes(id));
  const abrirConversacion = (c, mensajeId) => {
    const misma = leyendo && c.ids.includes(leyendo.mensajeId);
    const id = mensajeId ?? c.ids[c.ids.length - 1];
    setError(null);
    setAbierto(null);
    setConversacion({
      llave: misma ? leyendo.llave : `${claveDe(c)}-${id}`,
      mensajeId: id,
      enfocar: mensajeId === null ? 0 : (leyendo?.enfocar || 0) + 1,
      foco: id,
    });
  };
  const suya = leyendo && deLaPagina(leyendo.foco);
  const abierta = suya ? { clave: claveDe(suya), mensajeId: leyendo.foco } : null;
  const cerrarLector = () => {
    setAbierto(null);
    setConversacion(null);
  };
  // INBOX goes unmarked: only the mail of another folder says which one.
  const nombreCarpeta = (m) => {
    if (m.carpeta === 'INBOX') return '';
    const c = conteo.carpetas.find((x) => x.buzon_id === m.buzon_id && x.nombre === m.carpeta);
    if (c?.enviados || (!c && !m.entrante)) return 'Enviados';
    return c?.delimitador ? m.carpeta.split(c.delimitador).pop() : m.carpeta || '';
  };

  // The mail that keeps its place when the view changes: the open one if it is in the list, or the first row in view.
  const mailDeReferencia = () => {
    const ul = columna.current?.querySelector('ul');
    const filas = [...(ul?.querySelectorAll('li[data-ids]') || [])];
    const abiertoId = leyendo?.foco ?? abierto?.id;
    if (idsPagina.includes(abiertoId)) return abiertoId;
    const arriba = ul?.getBoundingClientRect().top;
    const fila = filas.find((li) => li.getBoundingClientRect().bottom > arriba) || filas[0];
    if (!fila) return null;
    const id = Number(fila.dataset.ids.split(' ').pop());
    return deLaPagina(id)?.coincidencias.at(-1) ?? id;
  };
  const cambiarVista = async (valor) => {
    eligioVista.current = true;
    const id = mailDeReferencia();
    setCambiando(true);
    setErrorVista(null);
    let lugar = null;
    if (id) {
      try {
        const { data } = await api.get('/mail/posicion', { params: { mensaje_id: id, agrupar: valor, ...parametros(filtros) } });
        lugar = data.offset;
      } catch {
        // without its place, the new view starts at the top
      }
    }
    if (!valor && leyendo) {
      setConversacion(null);
      abrir(leyendo.foco);
    }
    setOffset(Math.floor((lugar ?? 0) / LIMITE) * LIMITE);
    setIrA(lugar === null ? null : { id, agrupar: valor });
    setAgrupar(valor);
    setCambiando(false);
    try {
      await api.put('/mail/preferencias', { agrupar: valor });
    } catch {
      setErrorVista('No se pudo guardar cómo ver la lista: la próxima vez se abre como antes');
    }
  };

  const loadDrafts = async () => {
    const { data } = await api.get('/mail/borradores');
    return data;
  };
  // A draft saved from the floating window shows in the open list; if it cannot reload, opening one reads it again.
  const showIfOpen = (data) => setBorradores((shown) => shown && data);
  const draftsOpen = Boolean(borradores);
  useEffect(() => {
    if (savedDrafts > 0 && draftsOpen) loadDrafts().then(showIfOpen).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only after a save, not when the list opens
  }, [savedDrafts]);
  // With the text it has now: the window, another tab or the assistant may have changed it since the list loaded.
  const lastClick = useRef(0);
  const openDraft = async (id) => {
    lastClick.current += 1;
    const click = lastClick.current;
    try {
      const data = await loadDrafts();
      if (click !== lastClick.current) return; // another one was chosen meanwhile
      showIfOpen(data);
      const draft = data.find((b) => b.id === id);
      setError(draft ? null : 'Ese borrador ya no está');
      if (draft) compose({ ...draft, borrador_id: id });
    } catch {
      if (click === lastClick.current) setError('No se pudo abrir el borrador');
    }
  };

  const verBorradores = async () => {
    if (borradores) {
      setBorradores(null);
      return;
    }
    try {
      setBorradores(await loadDrafts());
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

  const bajar = async (mensajeId, adjunto) => {
    try {
      await downloadAttachment(mensajeId, adjunto, 'No se pudo bajar el adjunto');
    } catch (err) {
      setError(err.message);
    }
  };

  const responder = (mail) =>
    compose({
      buzon_id: mail.buzon_id,
      para: mail.contraparte ? [mail.contraparte] : [],
      asunto: asuntoRespuesta(mail.asunto),
      en_respuesta_a: mail.id,
    });

  const recibidosSinLeer = conteo.recibidos(filtros.buzon_id) ?? pagina.no_leidos; // the list's own, without the tree
  const carpeta = (key, label, Icono, activo, onClick) => (
    <button
      key={label}
      type="button"
      aria-label={label}
      aria-pressed={activo}
      className={`${styles.carpeta} ${activo ? styles.carpetaActiva : ''}`}
      onClick={onClick}
    >
      <Icono size={16} aria-hidden="true" />
      <span className={styles.carpetaNombre}>{label}</span>
      {key === 'recibidos' && recibidosSinLeer > 0 && (
        <span className={styles.contador} aria-label={`${recibidosSinLeer} sin leer`}>
          {recibidosSinLeer}
        </span>
      )}
    </button>
  );

  const pie = (
    <>
      {idsPagina.length === 0 && <li className={styles.vacio}>No hay mails</li>}
      {pagina.total > LIMITE && (
        <li className={styles.paginas}>
          <span className={styles.paginasTexto}>
            {offset + 1}–{Math.min(offset + LIMITE, pagina.total)} de {pagina.total}
          </span>
          <button
            type="button"
            className={styles.paginaBoton}
            aria-label="Anteriores"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - LIMITE))}
          >
            <ChevronLeft size={16} />
          </button>
          <button
            type="button"
            className={styles.paginaBoton}
            aria-label="Siguientes"
            disabled={offset + LIMITE >= pagina.total}
            onClick={() => setOffset(offset + LIMITE)}
          >
            <ChevronRight size={16} />
          </button>
        </li>
      )}
    </>
  );

  return (
    <div className={styles.page}>
      <header className={styles.barra}>
        <h1 className={styles.titulo}>Mail</h1>
        <select
          aria-label="Buzón"
          className={styles.buzonSelect}
          value={filtros.buzon_id}
          onChange={(e) => filtrar({ buzon_id: e.target.value, carpeta_servidor: '' })}
        >
          <option value="">Todos mis buzones</option>
          {buzones.map((b) => (
            <option key={b.id} value={b.id}>
              {b.direccion}
            </option>
          ))}
        </select>
        <label className={styles.buscar}>
          <Search size={14} aria-hidden="true" />
          <input
            aria-label="Buscar"
            className={styles.buscarInput}
            placeholder="Buscar asunto o remitente"
            value={filtros.q}
            onChange={(e) => filtrar({ q: e.target.value })}
          />
        </label>
        <button type="button" className={styles.miFirma} onClick={() => setEditandoFirma(true)}>
          <FileSignature size={14} aria-hidden="true" /> Mi firma
        </button>
        {puedeEscribir && (
          <button
            type="button"
            className={styles.nuevo}
            onClick={() => compose({ buzon_id: filtros.buzon_id ? Number(filtros.buzon_id) : undefined })}
          >
            <PenLine size={14} aria-hidden="true" /> Nuevo mail
          </button>
        )}
      </header>

      {(error || errorVista) && (
        <div className={styles.error} role="alert">
          {error || errorVista}
        </div>
      )}

      <div className={styles.columnas}>
        <nav className={styles.carpetas} aria-label="Carpetas">
          {CARPETAS.map((c) =>
            carpeta(
              c.key,
              c.label,
              c.Icono,
              !borradores && !filtros.carpeta_servidor && filtros.carpeta === c.key,
              // "Todos" is every mailbox: a folder of the tree had chosen one (owner 23/12).
              () => filtrar({ carpeta: c.key, carpeta_servidor: '', ...(c.key === '' && { buzon_id: '' }) }),
            ),
          )}
          <div className={styles.separador} />
          {carpeta('no_leidos', 'Sin leer', Mail, Boolean(filtros.no_leidos), () => filtrar({ no_leidos: !filtros.no_leidos }))}
          {carpeta('vinculo', 'Sin vincular', Unlink, Boolean(filtros.vinculo), () =>
            filtrar({ vinculo: filtros.vinculo ? '' : 'sin_vincular' }),
          )}
          {carpeta('borradores', 'Borradores', FileText, Boolean(borradores), verBorradores)}
          {conteo.carpetas.length > 0 && (
            <>
              <div className={styles.separador} />
              <ArbolCarpetas
                carpetas={conteo.carpetas}
                buzones={buzones}
                activa={!borradores && filtros.carpeta_servidor ? { buzon_id: Number(filtros.buzon_id), nombre: filtros.carpeta_servidor } : null}
                onElegir={(c) =>
                  filtrar({ buzon_id: String(c.buzon_id), carpeta: '', carpeta_servidor: c.nombre, no_leidos: false, vinculo: '' })
                }
              />
            </>
          )}
        </nav>

        {borradores ? (
          <ul className={styles.lista} aria-label="Borradores">
            {borradores.map((b) => (
              <li key={b.id}>
                <button type="button" className={styles.fila} onClick={() => openDraft(b.id)}>
                  <span className={styles.filaArriba}>
                    <span className={styles.remitente}>{(b.para || []).join(', ') || '(sin destinatario)'}</span>
                    {b.origen === 'mcp' && <span className={styles.origen}>IA</span>}
                  </span>
                  <span className={styles.asunto}>{b.asunto || '(sin asunto)'}</span>
                </button>
              </li>
            ))}
            {borradores.length === 0 && <li className={styles.vacio}>No tenés borradores</li>}
          </ul>
        ) : (
          <div ref={columna} className={styles.columnaLista}>
            <div className={styles.seleccionBarra}>
              {idsPagina.length > 0 && (
                <label className={styles.check}>
                  <input
                    type="checkbox"
                    aria-label="Seleccionar todos"
                    checked={paginaEntera}
                    onChange={() => seleccionar(idsPagina, !paginaEntera)}
                  />
                </label>
              )}
              {paginaEntera && faltanDelFiltro && (
                <button type="button" className={styles.seleccionarFiltro} onClick={seleccionarFiltro}>
                  {agrupada ? `Seleccionar las ${pagina.total} conversaciones` : `Seleccionar los ${pagina.total} de este filtro`}
                </button>
              )}
              <label className={styles.agrupar}>
                <input type="checkbox" checked={agrupar} disabled={cambiando} onChange={(e) => cambiarVista(e.target.checked)} />
                Agrupar por conversación
              </label>
            </div>
            {seleccion.size > 0 && (
              <AccionesMasivas
                ids={[...seleccion]}
                agrupado={agrupada}
                conversaciones={agrupada ? conversacionesElegidas() : null}
                enviados={seleccionados.filter((m) => m?.enviado).length}
                buzonUnico={buzonUnico}
                puedeEscribir={puedeEscribir}
                puedeVincular={puedeVincular}
                onAntes={anticiparAccion}
                onHecho={(data) => {
                  setSeleccion(new Set((data.fallidos || []).map((f) => f.id))); // what failed stays selected
                  setVersion((v) => v + 1);
                }}
                onQuitados={(ids) => {
                  if (abierto && ids.includes(abierto.id)) setAbierto(null);
                  if (!leyendo || !ids.includes(leyendo.mensajeId)) return;
                  // The rest of the conversation stays open.
                  const resto = (deLaPagina(leyendo.mensajeId)?.ids || []).filter((id) => !ids.includes(id));
                  const id = resto[resto.length - 1];
                  setConversacion(id ? { ...leyendo, mensajeId: id, enfocar: 0, foco: id } : null);
                }}
                onLimpiar={() => setSeleccion(new Set())}
              />
            )}
            {agrupada ? (
              <ListaConversaciones
                conversaciones={pagina.conversaciones}
                carga={pagina.carga}
                vista={pagina.vista}
                seleccion={seleccion}
                onSeleccionar={seleccionar}
                abierta={abierta}
                onAbrir={abrirConversacion}
                nombreCarpeta={nombreCarpeta}
              >
                {pie}
              </ListaConversaciones>
            ) : (
              <ul className={styles.lista} aria-label="Mails">
                {pagina.mensajes.map((m) => {
                  const noLeido = m.leido === false;
                  return (
                    <li key={m.id} data-ids={m.id} className={styles.filaSeleccionable}>
                      <label className={styles.check}>
                        <input
                          type="checkbox"
                          aria-label={`Seleccionar ${m.asunto || '(sin asunto)'}`}
                          checked={seleccion.has(m.id)}
                          onChange={() => alternar(m.id)}
                        />
                      </label>
                      <button
                        type="button"
                        className={`${styles.fila} ${abierto?.id === m.id ? styles.filaActiva : ''} ${noLeido ? styles.noLeido : ''}`}
                        data-leido={noLeido ? 'false' : 'true'}
                        onClick={() => abrir(m.id)}
                      >
                        {noLeido && <span className={styles.srOnly}>No leído</span>}
                        <span className={styles.filaArriba}>
                          <span className={styles.remitente}>{remitente(m)}</span>
                          <span className={styles.fecha}>{fechaCorta(m.fecha)}</span>
                        </span>
                        <span className={styles.asunto}>
                          {!m.entrante && <Send size={12} aria-label="Enviado" />}
                          <span className={styles.asuntoTexto}>{m.asunto || '(sin asunto)'}</span>
                          {m.tiene_adjuntos && <Paperclip size={12} aria-label="Con adjuntos" />}
                        </span>
                        <span className={styles.extracto}>{m.extracto}</span>
                        {m.vinculo && (
                          <span className={styles.filaCuenta}>
                            <CuentaTag vinculo={m.vinculo} />
                          </span>
                        )}
                      </button>
                    </li>
                  );
                })}
                {pie}
              </ul>
            )}
          </div>
        )}

        <PanelLector abierto={Boolean(leyendo || abierto)} filtros={filtros} onVolver={cerrarLector}>
          {leyendo ? (
            <LectorConversacion
              key={leyendo.llave}
              mensajeId={leyendo.mensajeId}
              enfocar={leyendo.enfocar}
              version={version}
              nombreCarpeta={nombreCarpeta}
              puedeResponder={puedeEscribir}
              onResponder={responder}
              onCerrar={cerrarLector}
              onVinculado={() => setVersion((v) => v + 1)}
              onBajar={bajar}
              onAbrir={anticiparLectura}
              onLeido={(id) => marcarLeidos([id])}
              onFoco={(id) => setConversacion({ ...leyendo, foco: id })}
            />
          ) : abierto ? (
            <MailLector
              mensaje={abierto}
              puedeResponder={puedeEscribir}
              onResponder={() => responder(abierto)}
              onCerrar={cerrarLector}
              onVinculado={vinculado}
              onAbrir={abrir}
              onBajar={(adjunto) => bajar(abierto.id, adjunto)}
            />
          ) : (
            <div className={styles.lectorVacio}>
              <Inbox size={20} aria-hidden="true" />
              <span>Elegí un mail para leerlo</span>
            </div>
          )}
        </PanelLector>
      </div>
      <ModalTesla
        isOpen={editandoFirma}
        onClose={() => setEditandoFirma(false)}
        title="Mi firma"
        subtitle="Va en los mails nuevos y en las respuestas; antes de enviar la podés cambiar o quitar"
        size="lg"
        closeOnOverlay={false}
      >
        {editandoFirma && (
          <FirmaForm url="/mail/firmas/mia" datos={{ nombre: yo?.nombre || '', email: yo?.email || '' }} />
        )}
      </ModalTesla>
    </div>
  );
}
