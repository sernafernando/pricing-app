import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { MessageCircle } from 'lucide-react';
import { useAuthStore } from '../store/authStore';
import ChatLista from '../components/whatsappBandeja/ChatLista';
import { CarpetasRiel, CarpetasSelect } from '../components/whatsappBandeja/Carpetas';
import { BANDEJA, TODOS, paramsOrganizacion } from '../components/whatsappBandeja/organizacion';
import { useOrganizacion } from '../components/whatsappBandeja/useOrganizacion';
import GestionarOrganizacion from '../components/whatsappBandeja/GestionarOrganizacion';
import { usePermisos } from '../contexts/PermisosContext';
import { SeccionesMenu, SeccionesSeparadores } from '../components/whatsappBandeja/Secciones';
import { ajustar, columnasGrilla, plegarCarpetas } from '../components/whatsappBandeja/secciones';
import { useAncho, useEscritorio, useSecciones } from '../components/whatsappBandeja/useSecciones';
import { useChatList } from '../components/whatsappBandeja/useChatList';
import AvisoVincular from '../components/whatsappVincular/AvisoVincular';
import Conversacion from '../components/whatsappBandeja/Conversacion';
import styles from '../components/whatsappBandeja/WhatsappBandeja.module.css';

// Filters a link may open the inbox on (the backend's `filtro`).
const FILTROS_LINK = ['mios', 'sin_responder', 'por_vincular', 'internos'];

/**
 * WhatsApp inbox (WAHA bandeja B3; owner L20-L21, artboard design/whatsapp-inbox/01): the stored chats the user may
 * read (`GET /whatsapp/chats`, `whatsapp.ver`, limited to his lines), the selected conversation and its customer panel
 * (B4). Replying from Pricing comes in B6, so the reply box is shown disabled. On a desktop screen each user orders and
 * resizes the sections (owner 04/12), saved for him; the phone layout does not change.
 * Folders and flags (owner L6-L8): my folders beside the list like a mailbox (a select below the desktop width) and
 * the flags as filters, both combined with the line, filter and search; "Todos los chats" keeps the list as it was.
 * The list, with its live changes, comes from `useChatList`; the open chat follows its own messages (`Conversacion`).
 * On a desktop screen the folders are one more section (owner 22/12): moved from Secciones and folded to a rail.
 */
export default function WhatsappBandeja() {
  // `?filtro=<key>` (Inicio → Mis pendientes): start on that filter; like `?chat=` it then leaves the address.
  const [searchParams, setSearchParams] = useSearchParams();
  const [filtroEntrada] = useState(() => (FILTROS_LINK.includes(searchParams.get('filtro')) ? searchParams.get('filtro') : null));
  const [carpeta, setCarpeta] = useState(TODOS);
  const [etiqueta, setEtiqueta] = useState(null);
  const [organizando, setOrganizando] = useState(false);
  const org = useOrganizacion();
  const { tienePermiso } = usePermisos();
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
  const [refresco, setRefresco] = useState(0); // bumped after the folders or flags change

  const paginaRef = useRef(null);
  const escritorio = useEscritorio();
  const usuarioId = useAuthStore((state) => state.user?.id);
  const { secciones, cambiar, restablecer } = useSecciones(escritorio, usuarioId);

  // A folder or flag deleted (here or elsewhere) is no longer asked for: back to every chat / no flag.
  const carpetaVigente =
    carpeta === TODOS || carpeta === BANDEJA || org.carpetas.some((c) => c.id === carpeta) ? carpeta : TODOS;
  const etiquetaVigente = org.etiquetas.some((e) => e.id === etiqueta) ? etiqueta : null;
  const conOrganizacion = org.disponible ? paramsOrganizacion(carpetaVigente, etiquetaVigente) : {};
  const chats = useChatList({ filtroInicial: filtroEntrada, organizacion: conOrganizacion, elegido, refresco });
  const { datos } = chats;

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
        {...chats.lista}
        elegido={elegido}
        onElegir={setElegido}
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
          fila={chats.filaViva}
          onCambio={() => chats.cambio(elegido)}
          onVisto={chats.visto}
          onNoLeido={(chatId) => {
            chats.noLeido(chatId);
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
