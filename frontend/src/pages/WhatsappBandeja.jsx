import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { MessageCircle } from 'lucide-react';
import api from '../services/api';
import { useAuthStore } from '../store/authStore';
import { useDebounce } from '../hooks/useDebounce';
import { useSSEChannel } from '../hooks/useSSEChannel';
import ChatLista from '../components/whatsappBandeja/ChatLista';
import { CarpetasRiel, CarpetasSelect } from '../components/whatsappBandeja/Carpetas';
import { BANDEJA, TODOS, paramsOrganizacion } from '../components/whatsappBandeja/organizacion';
import { useOrganizacion } from '../components/whatsappBandeja/useOrganizacion';
import GestionarOrganizacion from '../components/whatsappBandeja/GestionarOrganizacion';
import { usePermisos } from '../contexts/PermisosContext';
import { SeccionesMenu, SeccionesSeparadores } from '../components/whatsappBandeja/Secciones';
import { ajustar, columnasGrilla, plegarCarpetas } from '../components/whatsappBandeja/secciones';
import { useAncho, useEscritorio, useSecciones } from '../components/whatsappBandeja/useSecciones';
import { LIVE_CHANNEL, TAB_ID, mergePage, mergeRows } from '../components/whatsappBandeja/live';
import { useLiveReader } from '../components/whatsappBandeja/useLiveReader';
import AvisoVincular from '../components/whatsappVincular/AvisoVincular';
import Conversacion from '../components/whatsappBandeja/Conversacion';
import { motivo } from '../components/whatsappBandeja/formato';
import { useLoanEnd } from '../components/whatsappBandeja/lend/useLoanEnd';
import styles from '../components/whatsappBandeja/WhatsappBandeja.module.css';

const POR_PAGINA = 50;
const MAX_PAGINA = 100; // the most rows the API gives at once
const LIVE_GAP_MS = 2000; // a busy inbox asks for its changed rows at most this often
// Filters a link may open the inbox on (the backend's `filtro`).
const FILTROS_LINK = ['mios', 'sin_responder', 'por_vincular', 'internos'];

// The next page after the rows shown; a chat that moved between pages meanwhile is not shown twice.
const agregar = (filas, pagina) => [...filas, ...pagina.filter((c) => !filas.some((f) => f.chat_id === c.chat_id))];

/**
 * WhatsApp inbox (WAHA bandeja B3; owner L20-L21, artboard design/whatsapp-inbox/01): the stored chats the user may
 * read (`GET /whatsapp/chats`, `whatsapp.ver`, limited to his lines), the selected conversation and its customer panel
 * (B4). Replying from Pricing comes in B6, so the reply box is shown disabled. On a desktop screen each user orders and
 * resizes the sections (owner 04/12), saved for him; the phone layout does not change.
 * Folders and flags (owner L6-L8): my folders beside the list like a mailbox (a select below the desktop width) and
 * the flags as filters, both combined with the line, filter and search; "Todos los chats" keeps the list as it was.
 * Live (owner 23/12): an event names the chats with new messages and only those rows are asked for and replaced; the open
 * chat does the same with its messages (`Conversacion`).
 * On a desktop screen the folders are one more section (owner 22/12): moved from Secciones and folded to a rail.
 */
export default function WhatsappBandeja() {
  const [linea, setLinea] = useState(null);
  // `?filtro=<key>` (Inicio → Mis pendientes): start on that filter; like `?chat=` it then leaves the address.
  const [searchParams, setSearchParams] = useSearchParams();
  const [filtro, setFiltro] = useState(() => (FILTROS_LINK.includes(searchParams.get('filtro')) ? searchParams.get('filtro') : null));
  const [q, setQ] = useState('');
  const [carpeta, setCarpeta] = useState(TODOS);
  const [etiqueta, setEtiqueta] = useState(null);
  const [organizando, setOrganizando] = useState(false);
  const org = useOrganizacion();
  const { tienePermiso } = usePermisos();
  const buscado = useDebounce(q.trim(), 300);
  const [datos, setDatos] = useState(null);
  const [lineas, setLineas] = useState([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState(null);
  // `?chat=<id>`: a link from elsewhere in Pricing (the Métricas por fuera Clientes ranking) opens that chat; one the
  // user may not read says so, like any chat that cannot be opened.
  // The link then leaves the address, so going back to the list and reloading does not open it again.
  const [elegido, setElegido] = useState(() => {
    const chat = searchParams.get('chat');
    return chat && /^\d+$/.test(chat) ? Number(chat) : null;
  });
  const chatLink = searchParams.get('chat');
  const filtroLink = searchParams.get('filtro');
  useEffect(() => {
    if (chatLink === null && filtroLink === null) return;
    if (/^\d+$/.test(chatLink ?? '')) setElegido(Number(chatLink)); // also with the inbox already open (the top bar)
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete('chat');
        next.delete('filtro');
        return next;
      },
      { replace: true },
    );
  }, [chatLink, filtroLink, setSearchParams]);
  const [ahora] = useState(() => new Date());
  const [ahoraLista, setAhoraLista] = useState(ahora); // the list's times follow its live changes
  const [filaViva, setFilaViva] = useState(null); // the open chat's row, as the last event left it
  const [refresco, setRefresco] = useState(0); // bumped after the folders or flags change

  const consulta = useRef(0); // bumps on every new line / filter / search
  const paginaRef = useRef(null);
  const escritorio = useEscritorio();
  const usuarioId = useAuthStore((state) => state.user?.id);
  const { secciones, cambiar, restablecer } = useSecciones(escritorio, usuarioId);

  // A folder or flag deleted (here or elsewhere) is no longer asked for: back to every chat / no flag.
  const carpetaVigente =
    carpeta === TODOS || carpeta === BANDEJA || org.carpetas.some((c) => c.id === carpeta) ? carpeta : TODOS;
  const etiquetaVigente = org.etiquetas.some((e) => e.id === etiqueta) ? etiqueta : null;
  const conOrganizacion = org.disponible ? paramsOrganizacion(carpetaVigente, etiquetaVigente) : {};
  const claveOrganizacion = JSON.stringify(conOrganizacion);

  const parametros = (offset) => {
    const params = { limit: POR_PAGINA, offset, ...conOrganizacion };
    if (linea) params.phone_id = linea;
    if (filtro) params.filtro = filtro;
    if (buscado) params.q = buscado;
    return params;
  };

  // The list, with the unread marks this tab saved while the answer was on its way (it was computed before them).
  const marcas = useRef({ n: 0, porChat: new Map() });
  const llegados = useRef(new Map()); // chat -> the newest message a live event named
  const pedirLista = async (params) => {
    const desde = marcas.current.n;
    const { data } = await api.get('/whatsapp/chats', { params });
    const items = data.items.map((c) => {
      const marca = marcas.current.porChat.get(c.chat_id);
      return marca?.n > desde ? { ...c, ...marca.cambios } : c;
    });
    return { ...data, items };
  };

  useEffect(() => {
    let vigente = true;
    consulta.current += 1;
    setCargando(true);
    setError(null);
    const params = parametros(0);
    pedirLista(params)
      .then((data) => {
        if (!vigente) return;
        setDatos(data);
        setLineas(data.lineas);
        setAhoraLista(new Date());
      })
      .catch((e) => vigente && setError(motivo(e, 'No se pudieron traer los chats.')))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `parametros` reads exactly these
  }, [linea, filtro, buscado, refresco, claveOrganizacion]);

  const mas = () => {
    setCargando(true);
    const params = parametros(datos.items.length);
    const pedido = consulta.current;
    pedirLista(params)
      // A page asked for another line, filter or search arrives late: dropped, never appended to the new list.
      .then((data) => pedido === consulta.current && setDatos((actual) => ({ ...data, items: agregar(actual.items, data.items) })))
      .catch((e) => pedido === consulta.current && setError(motivo(e, 'No se pudieron traer más chats.')))
      .finally(() => pedido === consulta.current && setCargando(false));
  };

  // Live: only the rows an event names (or, after a disconnection, the loaded page again), merged in place: no loading
  // state, and the rows that did not change keep their DOM nodes. A failure is retried by the reader, without a message.
  // It waits for a full load of the list to land: that older answer would undo what an event just brought.
  const leer = async ({ ids, resync }) => {
    const pedido = consulta.current;
    const pedir = (params) =>
      pedirLista({ ...parametros(0), ...params }).then((data) => {
        if (pedido !== consulta.current) return null; // another line, filter or search meanwhile: it asked for its own list
        setLineas(data.lineas);
        setAhoraLista(new Date());
        return data;
      });
    let abierta = null;
    try {
      if (resync) {
        const data = await pedir({ limit: Math.min(MAX_PAGINA, Math.max(POR_PAGINA, datos.items.length)) });
        if (!data) return;
        setDatos((actual) => ({ ...data, items: mergePage(actual.items, data.items, { total: data.total }) }));
        abierta = data.items.find((c) => c.chat_id === elegido);
      }
      if (ids.length) {
        const data = await pedir({ limit: MAX_PAGINA, chat_ids: ids.join(',') });
        if (!data) return;
        setDatos((actual) => ({
          ...data,
          items: mergeRows(actual.items, ids, data.items, { hasMore: actual.items.length < actual.total }),
        }));
        abierta = data.items.find((c) => c.chat_id === elegido) ?? abierta;
      }
      if (!abierta && elegido && (resync || ids.includes(elegido))) {
        // The open chat is not in the filtered list (it was just answered, say): its header still follows it.
        const { data } = await api.get('/whatsapp/chats', { params: { limit: 1, offset: 0, chat_ids: String(elegido) } });
        abierta = data.items.find((c) => c.chat_id === elegido);
      }
      if (abierta) setFilaViva(abierta);
    } catch (e) {
      if (pedido !== consulta.current) return;
      if (e?.response?.status !== 403) throw e; // the reader tries again
      setDatos(null); // no longer the user's to read: nothing else is asked for
      setError(motivo(e, 'No se pudieron traer los chats.'));
    }
  };
  // My own unread count on a chat, changed here at once; my other tabs get it through the live event.
  const sinLeer = (chatId, cambios) => {
    marcas.current.n += 1;
    marcas.current.porChat.set(chatId, { n: marcas.current.n, cambios });
    setDatos((actual) => actual && { ...actual, items: actual.items.map((c) => (c.chat_id === chatId ? { ...c, ...cambios } : c)) });
  };

  const vivo = useLiveReader({ read: leer, gapMs: LIVE_GAP_MS, maxIds: MAX_PAGINA, ready: datos != null && !cargando });
  useSSEChannel(
    LIVE_CHANNEL,
    ({ data }) => {
      if (data.origin === TAB_ID) return; // this tab marked it: its row has it already
      if (data.resync) {
        vivo.current.resync();
        return;
      }
      const nuevos = data.chats.filter((c) => c.new); // ticks do not show in the list
      nuevos.forEach((c) => llegados.current.set(c.chat_id, Math.max(llegados.current.get(c.chat_id) ?? 0, ...c.message_ids)));
      vivo.current.changed(nuevos.map((c) => c.chat_id));
    },
    { onOpen: () => vivo.current.resync() },
  );

  // A loan that ends with the inbox open takes its rows away.
  useLoanEnd((datos?.items ?? []).map((c) => c.prestado_hasta), () => vivo.current.resync());

  // Without an open chat there is no customer panel: its column is left out so the empty conversation fills the rest.
  const anchoPagina = useAncho(paginaRef, escritorio);
  // The sections offered: the folders only when they can be read.
  const visibles = secciones.orden.filter((k) => k !== 'carpetas' || org.disponible);
  // The sections shown (no panel without an open chat), as they fit on the page: the conversation keeps 360 px.
  const enGrilla = ajustar({ ...secciones, orden: visibles.filter((k) => k !== 'panel' || elegido) }, anchoPagina);
  const estilo = escritorio
    ? {
        '--wa-columnas': columnasGrilla(enGrilla),
        ...Object.fromEntries(enGrilla.orden.map((k, i) => [`--wa-orden-${k}`, String(i)])),
      }
    : undefined;

  const carpetasProps = {
    carpetas: org.carpetas,
    conteos: datos?.carpetas,
    carpeta: carpetaVigente,
    onCarpeta: setCarpeta,
    onOrganizar: () => setOrganizando(true),
  };
  const plegada = secciones.carpetasPlegada;

  return (
    <div className={styles.marco}>
    <AvisoVincular />
    <div className={styles.bandeja}>
    <div
      ref={paginaRef}
      data-secciones
      className={`${styles.pagina} ${escritorio ? styles.ajustable : ''} ${elegido ? styles.conChat : ''}`}
      style={estilo}
    >
      <h1 className={styles.oculto}>WhatsApp</h1>
      {escritorio && org.disponible && (
        <CarpetasRiel {...carpetasProps} plegada={plegada} onPlegar={() => cambiar((s) => plegarCarpetas(s, !plegada))} />
      )}
      <ChatLista
        lineas={lineas}
        linea={linea}
        onLinea={setLinea}
        q={q}
        onQ={setQ}
        filtro={filtro}
        onFiltro={setFiltro}
        datos={datos}
        cargando={cargando}
        error={error}
        elegido={elegido}
        onElegir={setElegido}
        onMas={mas}
        ahora={ahoraLista}
        acciones={
          escritorio && <SeccionesMenu secciones={secciones} visibles={visibles} onCambiar={cambiar} onRestablecer={restablecer} />
        }
        carpetaSelect={!escritorio && org.disponible && <CarpetasSelect {...carpetasProps} />}
        etiquetas={org.disponible ? org.etiquetas : []}
        etiqueta={etiquetaVigente}
        onEtiqueta={setEtiqueta}
      />
      {elegido ? (
        <Conversacion
          key={elegido}
          chatId={elegido}
          ahora={ahora}
          fila={filaViva}
          onCambio={() => {
            vivo.current.changed([elegido]); // its own row, wherever it is in the list
            vivo.current.resync(); // and the others: the change may reach other chats of the same customer
          }}
          onVisto={(chatId, hasta) => {
            // Something newer arrived while this was being saved: the server says what is left unread.
            if (llegados.current.get(chatId) > hasta) vivo.current.changed([chatId]);
            else sinLeer(chatId, { unread: 0, marked_unread: false });
          }}
          onNoLeido={(chatId) => {
            sinLeer(chatId, { marked_unread: true });
            setElegido((actual) => (actual === chatId ? null : actual)); // open, it would be seen again
          }}
          onElegir={setElegido}
          onVolver={() => setElegido(null)}
          organizacion={
            org.disponible
              ? { carpetas: org.carpetas, etiquetas: org.etiquetas, onEtiqueta: setEtiqueta, onOrganizar: () => setOrganizando(true) }
              : null
          }
        />
      ) : (
        <section className={`${styles.conversacion} ${styles.sinChat}`} aria-label="Conversación">
          <MessageCircle size={32} aria-hidden="true" />
          <p>Elegí un chat para ver la conversación</p>
        </section>
      )}
      {escritorio && <SeccionesSeparadores secciones={enGrilla} onCambiar={cambiar} contenedor={paginaRef} />}
    </div>
      {organizando && (
        <GestionarOrganizacion
          org={org}
          puedeGlobales={tienePermiso('whatsapp.etiquetas_globales')}
          onClose={() => {
            setOrganizando(false);
            setRefresco((n) => n + 1); // the list's flags and folder counts follow the changes
          }}
        />
      )}
    </div>
    </div>
  );
}
