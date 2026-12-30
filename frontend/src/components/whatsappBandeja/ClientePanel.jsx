import { useEffect, useId, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Ban, Building2, EyeOff, IdCard, MessageCircle, Receipt, Unlink, UserCheck, UserPlus, X } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import ModalTesla, { ModalFooterButtons } from '../ModalTesla';
import ClienteContacto from '../metricasMl/ClienteContacto';
import ClienteLlamadas from '../metricasMl/ClienteLlamadas';
import CrearEnOdoo from '../odoo/CrearEnOdoo';
import BuscarCliente from '../whatsappNumeros/BuscarCliente';
import AltaPendiente from '../clientes/AltaPendiente';
import ClienteAltaModal from '../clientes/ClienteAltaModal';
import SinClaveOdoo from '../clientes/SinClaveOdoo';
import { sinClaveDe } from '../clientes/claveOdoo';
import ProductosMencionados from './ProductosMencionados';
import { ESTADOS, claveDia, cuando, fechaHora, motivo, pesos, telefono, titulo } from './formato';
import { LendSection } from './lend/LendChats';
import styles from './WhatsappBandeja.module.css';

// Purchases and calls are the Métricas "Clientes" data (por fuera), behind its own permission (plan F7).
const PERMISO_COMPRAS = 'ventas_fuera.ver_metricas_pdf';
const ULTIMAS = 5;
// The customer's ficha in Clientes (`?cliente=` opens it on arrival), for who may open that screen.
const PERMISO_FICHA = 'clientes.ver';
// While a create of the chat's customer is going on, how often it is asked whether it ended.
const REVISAR_ALTA_MS = 30_000;

/**
 * "Crear cliente" still going on for the chat's number, told to everybody who may link it: who is creating it and its
 * state. One left to GBP is checked there by who creates customers (`AltaPendiente`).
 */
function AltaEnCurso({ pendiente, ahora, puedeRevisar, onVinculado, onLiberado }) {
  const quien = pendiente.creado_por || 'Otro usuario';
  const cual = `(${[pendiente.documento_tipo, pendiente.documento].filter(Boolean).join(' ')})`;
  const desde = fechaHora(pendiente.creado_el, ahora);
  if (pendiente.estado === 'en_curso') {
    return (
      <p className={styles.panelNota} role="status">
        {`${quien} está creando el cliente de este chat ${cual}. Empezó: ${desde}. Cuando termine, el chat se vincula solo.`}
      </p>
    );
  }
  const texto = `${quien} creó el cliente de este chat ${cual} y falta que GBP lo confirme. Empezó: ${desde}. Cuando GBP lo confirme, el chat se vincula solo.`;
  return puedeRevisar ? (
    <AltaPendiente documento={pendiente.documento} mensaje={texto} onVinculado={onVinculado} onLiberado={onLiberado} />
  ) : (
    <p className={styles.panelNota} role="status">
      {texto}
    </p>
  );
}

/** The day one year before `ahora`, as YYYY-MM-DD in Buenos Aires. */
function haceUnAnio(ahora) {
  const d = new Date(ahora);
  d.setFullYear(d.getFullYear() - 1);
  return claveDia(d);
}

/**
 * The customer's purchases por fuera in the last 12 months (`GET /ml-metricas/board/clientes/compras`): total with
 * IVA, number of invoices (credit notes are returns, not operations), last purchase and the latest documents.
 */
function Compras({ custId, ahora }) {
  const [compras, setCompras] = useState(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let vigente = true;
    const params = { canal: 'fuera', cliente: `c:${custId}`, date_from: haceUnAnio(ahora), date_to: claveDia(ahora) };
    api
      .get('/ml-metricas/board/clientes/compras', { params })
      .then(({ data }) => vigente && setCompras(data.compras))
      .catch(() => vigente && setError(true));
    return () => {
      vigente = false;
    };
  }, [custId, ahora]);

  if (error) return <p className={styles.panelNota}>No se pudieron cargar las compras.</p>;
  if (!compras) return <p className={styles.panelNota}>Cargando compras…</p>;
  if (!compras.length) return <p className={styles.panelNota}>Sin compras por fuera en los últimos 12 meses.</p>;
  const total = compras.reduce((suma, c) => suma + c.importe_con_iva, 0);
  const facturas = compras.filter((c) => !c.devolucion);
  const ultima = facturas.map((c) => c.fecha).filter(Boolean).sort().at(-1);
  return (
    <>
      <div className={styles.kpis}>
        <div className={styles.kpi}>
          <span>Total con IVA</span>
          <strong>{pesos(total)}</strong>
        </div>
        <div className={styles.kpi}>
          <span>Operaciones</span>
          <strong>{facturas.length}</strong>
        </div>
        <div className={styles.kpi}>
          <span>Última compra</span>
          <strong>{ultima ? cuando(`${ultima}T12:00:00-03:00`, ahora) : '—'}</strong>
        </div>
      </div>
      <ul className={styles.documentos} aria-label="Últimas compras">
        {compras.slice(0, ULTIMAS).map((c) => (
          <li key={c.operacion_id}>
            <Receipt size={14} aria-hidden="true" />
            <span className={styles.documento}>
              {c.documento}
              {c.devolucion && <span className={`${styles.chip} ${styles.tono_neutro}`}>Devolución</span>}
            </span>
            <span className={styles.importe}>{pesos(c.importe_con_iva)}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

function OtrosChats({ chats, onElegir }) {
  const id = useId();
  if (!chats.length) return null;
  return (
    <section className={styles.panelSeccion} aria-labelledby={id}>
      <h3 id={id}>Otros chats</h3>
      <ul className={styles.otros}>
        {chats.map((c) => (
          <li key={c.chat_id}>
            <button type="button" className={styles.otro} onClick={() => onElegir(c.chat_id)}>
              <MessageCircle size={14} aria-hidden="true" />
              <span className={styles.otroTexto}>
                {titulo(c)}
                <span className={styles.panelNota}>
                  {telefono(c.telefono)} · {c.linea}
                </span>
              </span>
              <span className={styles.filaHora}>{cuando(c.ultimo_mensaje)}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * The customer panel of the WhatsApp inbox (WAHA bandeja B4, artboard 01 right pane). A linked chat shows the
 * customer with its effective vendedor, contacts and linker A (`ClienteContacto`, the same as Métricas → Clientes),
 * its purchases and calls when the user may see Métricas por fuera, its other chats and "Desvincular". An unlinked
 * chat shows the customer search to link it, "Crear cliente" (preloaded from the chat, linked by itself), Prospecto, Descartar and "Marcar como interno". Under 1180 px it is a
 * drawer (`abierto`, `onCerrar`); on a phone (`hoja`, B5) a bottom sheet with the linked customer in tabs. `onCambio`
 * reloads the chat and the list after a change; `onRevisar` only the chat, while a create of its customer goes on (its
 * link reaches the list by itself).
 */
export default function ClientePanel({ id, detalle, abierto, onCerrar, onCambio, onRevisar, onElegir, ahora, hoja = false }) {
  const ids = useId();
  const { tienePermiso } = usePermisos();
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState(null);
  const [aviso, setAviso] = useState(null);
  const [clave, setClave] = useState(null); // refused: no Odoo key of their own
  const chat = detalle.chat;
  const contactos = detalle.cliente;
  const puedeVincular = tienePermiso('whatsapp.vincular');

  const [pestana, setPestana] = useState('historial');
  const [deshacer, setDeshacer] = useState(false); // right after linking: the link and the phone it added can be undone
  const hojaRef = useRef(null);

  // The sheet is modal: it takes the focus once when it opens (never again while typing in it) and gives it back to
  // what opened it (the customer bar) when it closes.
  useEffect(() => {
    if (!hoja || !abierto) return undefined;
    const previo = document.activeElement;
    hojaRef.current?.focus();
    return () => previo?.focus?.();
  }, [hoja, abierto]);

  // If an action inside the open sheet unmounts or disables the focused button (link, unlink, state change), pull
  // focus back to the sheet so Escape and the Tab trap keep working without stealing focus while typing.
  useEffect(() => {
    if (!hoja || !abierto || !hojaRef.current) return;
    if (!hojaRef.current.contains(document.activeElement)) hojaRef.current.focus();
  }, [hoja, abierto, chat.cust_id, chat.estado, deshacer, ocupado, contactos]);

  // Escape closes only this sheet (a key handled inside, never a document listener); Tab stays inside it.
  const alTeclear = (e) => {
    // While the familiar confirmation is open its keys are its own (ModalTesla listens on document; it is a portal,
    // so they also bubble here through React): Escape closes only it, never the sheet behind it.
    if (preguntaFamiliar || !hojaRef.current?.contains(e.target)) return;
    if (e.key === 'Escape') {
      e.stopPropagation();
      onCerrar();
      return;
    }
    if (e.key !== 'Tab') return;
    const enfocables = [
      ...hojaRef.current.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex="0"]'),
    ].filter((el) => el.getAttribute('tabindex') !== '-1'); // the inactive tabs are skipped by Tab
    if (!enfocables.length) return;
    const primero = enfocables[0];
    const ultimo = enfocables.at(-1);
    if (e.shiftKey && (document.activeElement === primero || document.activeElement === hojaRef.current)) {
      e.preventDefault();
      ultimo.focus();
    } else if (!e.shiftKey && document.activeElement === ultimo) {
      e.preventDefault();
      primero.focus();
    }
  };

  // `enError` goes before the reason of a failure. Answers whether it worked.
  const accion = async (pedido, mensaje, recienVinculado = false, enError = '') => {
    setOcupado(true);
    setError(null);
    setClave(null);
    setAviso(null);
    setDeshacer(false);
    try {
      await pedido();
      setAviso(mensaje);
      setDeshacer(recienVinculado);
      onCambio();
      return true;
    } catch (e) {
      const falta = sinClaveDe(e);
      if (falta) setClave(falta);
      if (!falta || enError) setError(`${enError}${falta ? '' : motivo(e, 'No se pudo guardar. Probá de nuevo.')}`);
      return false;
    } finally {
      setOcupado(false);
    }
  };
  // Links the chat to an existing customer: found by the search, or picked in the "Nuevo cliente" window.
  const vincular = (cliente) =>
    accion(
      () => api.post(`/whatsapp/chats/${chat.chat_id}/vincular`, { cust_id: cliente.cust_id }),
      `Vinculado a ${cliente.cust_name ?? cliente.nombre ?? cliente.cust_id}`,
      true,
    );
  // "Crear cliente" (owner 23/12): the "Nuevo cliente" window preloaded from the chat. The create links the chat by
  // itself; when it could not, it is tried here and then offered again: the customer exists, so it is never recreated.
  const puedeCrear = tienePermiso('clientes.crear');
  const [alta, setAlta] = useState(false);
  const [sugerencias, setSugerencias] = useState(null);
  const [porVincular, setPorVincular] = useState(null); // created, not linked
  const abrirAlta = () => {
    setAlta(true);
    setSugerencias(null);
    api
      .get(`/whatsapp/chats/${chat.chat_id}/alta`)
      .then(({ data }) => {
        setSugerencias(data);
        if (data.alta_pendiente) {
          // Someone started it since this panel loaded: the reload tells who.
          setAlta(false);
          onCambio();
        }
      })
      .catch(() => setSugerencias({ error: true }));
  };
  const elegirExistente = (cliente) => {
    setAlta(false);
    vincular(cliente);
  };
  const chatOcupado = (motivoRechazo) => {
    setAlta(false);
    setAviso(null);
    setDeshacer(false);
    setError(motivoRechazo);
    onCambio();
  };
  const vincularCreado = async (cliente) => {
    setAlta(false);
    const hecho = await accion(
      async () => {
        if (cliente.chat_vinculado !== chat.chat_id) {
          await api.post(`/whatsapp/chats/${chat.chat_id}/vincular`, { cust_id: cliente.cust_id });
        }
      },
      `Vinculado a ${cliente.nombre ?? cliente.cust_id}`,
      true,
      `El cliente N° ${cliente.cust_id} · ${cliente.nombre} se creó, pero el chat no se vinculó. `,
    );
    // A failure may be someone else's change of the chat: show how it is now.
    if (!hecho) onCambio();
    setPorVincular(hecho ? null : { ...cliente, chat_vinculado: null });
  };
  // The create of this chat's number still going on, whoever started it (the backend takes no other): asked again until
  // it ends.
  const enCurso = chat.cust_id ? null : (detalle.alta_pendiente ?? null);
  const recargarChat = useRef(onRevisar);
  useEffect(() => {
    recargarChat.current = onRevisar;
  });
  const esperandoAlta = enCurso !== null;
  useEffect(() => {
    if (!esperandoAlta) return undefined;
    const reloj = setInterval(() => recargarChat.current(), REVISAR_ALTA_MS);
    return () => clearInterval(reloj);
  }, [esperandoAlta]);
  // It ended and the chat has no customer: created without the link ("Vincular" is offered), or never created.
  const documentoEnCurso = enCurso?.documento ?? null;
  const documentoPrevio = useRef(null);
  const sinCliente = !chat.cust_id;
  useEffect(() => {
    if (documentoEnCurso || !sinCliente) {
      documentoPrevio.current = documentoEnCurso;
      return undefined;
    }
    // Remembered until it is known: the window may be open, or the search may fail and is asked again.
    if (!documentoPrevio.current || alta || !puedeCrear) return undefined;
    let vigente = true;
    let reloj = null;
    const averiguar = () =>
      api
        .get('/clientes/alta/buscar', { params: { documento: documentoPrevio.current } })
        .then(({ data }) => {
          if (!vigente || data.alta_pendiente) return;
          clearInterval(reloj);
          documentoPrevio.current = null;
          if (data.existentes.length) setPorVincular(data.existentes[0]);
          else setAviso('El cliente no se creó. Podés crearlo de nuevo.');
        })
        .catch(() => {});
    reloj = setInterval(averiguar, REVISAR_ALTA_MS);
    averiguar();
    return () => {
      vigente = false;
      clearInterval(reloj);
    };
  }, [documentoEnCurso, sinCliente, alta, puedeCrear]);
  const estado = (nuevo, mensaje) => accion(() => api.put(`/whatsapp/chats/${chat.chat_id}/estado`, { estado: nuevo }), mensaje);

  // Familiar (owner L10): only the owner of the chat's line marks it; the backend hides it from everyone else.
  const familiar = detalle.familiar === true;
  const [preguntaFamiliar, setPreguntaFamiliar] = useState(false);
  const cambiarFamiliar = () => {
    setPreguntaFamiliar(false);
    accion(
      () => (familiar ? api.delete(`/whatsapp/chats/${chat.chat_id}/familiar`) : api.post(`/whatsapp/chats/${chat.chat_id}/familiar`, {})),
      familiar ? 'Ya no es familiar.' : 'Marcado como familiar: solo vos lo ves.',
    );
  };
  const seccionFamiliar = detalle.puede_marcar_familiar === true && (
    <section className={styles.panelSeccion} aria-labelledby={`${ids}-familiar`}>
      <h3 id={`${ids}-familiar`} className={styles.panelEtiqueta}>
        <EyeOff size={13} aria-hidden="true" /> Familiar
      </h3>
      {familiar && <p className={styles.panelNota}>Familiar: solo lo ves vos.</p>}
      <button
        type="button"
        className="btn-tesla outline-subtle-primary sm"
        disabled={ocupado || (!familiar && Boolean(chat.cust_id))}
        aria-describedby={!familiar && chat.cust_id ? `${ids}-familiar-pista` : undefined}
        onClick={() => setPreguntaFamiliar(true)}
      >
        {familiar ? 'Quitar familiar' : 'Marcar como familiar'}
      </button>
      {!familiar && chat.cust_id ? (
        <p id={`${ids}-familiar-pista`} className={styles.panelNota}>
          Para marcarlo como familiar, primero desvinculalo del cliente.
        </p>
      ) : null}
      <ModalTesla
        isOpen={preguntaFamiliar}
        onClose={() => setPreguntaFamiliar(false)}
        title={familiar ? 'Quitar familiar' : 'Marcar como familiar'}
        size="sm"
        closeOnOverlay={false}
        footer={<ModalFooterButtons onCancel={() => setPreguntaFamiliar(false)} onConfirm={cambiarFamiliar} confirmText={familiar ? 'Quitar' : 'Marcar'} />}
      >
        <p className={styles.panelNota}>
          {familiar
            ? 'Quien lea esta línea va a poder verlo otra vez: administradores y quien te cubra por vacaciones.'
            : 'Solo vos vas a ver este chat. Los administradores, quien lea todas las líneas y quien te cubra por vacaciones no lo ven ni pueden escribirle.'}
        </p>
      </ModalTesla>
    </section>
  );

  const verCompras = tienePermiso(PERMISO_COMPRAS);
  // "Crear en Odoo" from this chat: back to it by its link, tied to the customer when there is one. Never from a
  // familiar chat: its name and number must not leave for Odoo.
  const odoo = !detalle.familiar && (
    <CrearEnOdoo
      nombre={`Seguir a ${titulo(chat)}`}
      ruta={`/whatsapp?chat=${chat.chat_id}`}
      custId={chat.cust_id || undefined}
      detalle={`Chat de WhatsApp con ${titulo(chat)}${chat.linea ? ` (${chat.linea})` : ''}`}
    />
  );
  const cabecera = chat.cust_id ? (
    <section className={styles.panelSeccion}>
      <p className={styles.panelEtiqueta}>
        <Building2 size={13} aria-hidden="true" /> Cliente vinculado
      </p>
      <h3 className={styles.panelCliente}>{chat.cliente || `Cliente ${chat.cust_id}`}</h3>
      <p className={styles.numero}>Cód. {chat.cust_id}</p>
      <div className={styles.panelAcciones}>
        {tienePermiso(PERMISO_FICHA) && (
          <Link
            to={`/clientes?cliente=${chat.cust_id}`}
            className="btn-tesla outline-subtle-primary sm"
            aria-label={`Ver ficha de ${chat.cliente || `Cliente ${chat.cust_id}`}`}
          >
            <IdCard size={14} aria-hidden="true" /> Ver ficha
          </Link>
        )}
        {odoo}
        {puedeVincular && (
          <button
            type="button"
            className="btn-tesla outline-subtle-primary sm"
            disabled={ocupado}
            onClick={() => accion(() => api.delete(`/whatsapp/chats/${chat.chat_id}/vinculo`), 'Chat desvinculado')}
          >
            <Unlink size={14} aria-hidden="true" /> Desvincular
          </button>
        )}
      </div>
    </section>
  ) : null;
  const contacto = chat.cust_id && contactos && (
    <section className={styles.panelSeccion} aria-labelledby={`${ids}-contacto`}>
      <h3 id={`${ids}-contacto`}>Contacto y vendedor</h3>
      <ClienteContacto
        row={{ codigo: String(chat.cust_id), vendedor_cliente: contactos.vendedor, telefonos: contactos.telefonos, emails: contactos.emails }}
        onChange={onCambio}
      />
    </section>
  );
  const historial = chat.cust_id && verCompras && (
    <>
      <section className={styles.panelSeccion} aria-labelledby={`${ids}-compras`}>
        <h3 id={`${ids}-compras`}>Compras por fuera · últimos 12 meses</h3>
        <Compras custId={chat.cust_id} ahora={ahora} />
      </section>
      <section className={styles.panelSeccion}>
        <ClienteLlamadas cliente={`c:${chat.cust_id}`} nombre={chat.cliente} canal="fuera" />
      </section>
    </>
  );
  const sinVincular = !chat.cust_id && (
    <section className={styles.panelSeccion}>
      <p className={styles.panelEtiqueta}>
        <Building2 size={13} aria-hidden="true" /> {(ESTADOS[chat.estado] || ESTADOS.pendiente).texto}
      </p>
      <h3 className={styles.panelCliente}>{titulo(chat)}</h3>
      {odoo}
      {familiar ? (
        <p className={styles.panelNota}>Es un chat familiar: no se vincula a clientes.</p>
      ) : chat.estado === 'interno' ? (
        <p className={styles.panelNota}>Es un número interno: no se vincula a clientes. Se quita desde Números para vincular.</p>
      ) : puedeVincular ? (
        <>
          <BuscarCliente
            chatId={chat.chat_id}
            telefono={telefono(chat.telefono)}
            variante="hoja"
            ocupado={ocupado}
            onElegir={vincular}
          />
          {enCurso && !alta && (
            <AltaEnCurso
              pendiente={enCurso}
              ahora={ahora}
              puedeRevisar={puedeCrear}
              onVinculado={vincularCreado}
              onLiberado={onCambio}
            />
          )}
          <div className={styles.panelAcciones}>
            {porVincular && (
              <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado} onClick={() => vincularCreado(porVincular)}>
                <Building2 size={14} aria-hidden="true" /> Vincular N° {porVincular.cust_id}
              </button>
            )}
            {puedeCrear && !porVincular && !enCurso && (
              <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado} onClick={abrirAlta}>
                <UserPlus size={14} aria-hidden="true" /> Crear cliente
              </button>
            )}
            {chat.estado === 'pendiente' ? (
              <>
                <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado} onClick={() => estado('prospecto', 'Marcado como prospecto')}>
                  <UserPlus size={14} aria-hidden="true" /> Prospecto
                </button>
                <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado} onClick={() => estado('no_cliente', 'Chat descartado')}>
                  <Ban size={14} aria-hidden="true" /> Descartar
                </button>
              </>
            ) : (
              <button type="button" className="btn-tesla outline-subtle-primary sm" disabled={ocupado} onClick={() => estado('pendiente', 'Volvió a Por vincular')}>
                Volver a Por vincular
              </button>
            )}
            {tienePermiso('whatsapp.config') && (
              <button
                type="button"
                className="btn-tesla outline-subtle-primary sm"
                disabled={ocupado}
                onClick={() => accion(() => api.post(`/whatsapp/chats/${chat.chat_id}/interno`, {}), 'Marcado como interno')}
              >
                <UserCheck size={14} aria-hidden="true" /> Marcar como interno
              </button>
            )}
          </div>
          {alta && (
            <ClienteAltaModal
              isOpen
              onClose={() => setAlta(false)}
              onCreated={vincularCreado}
              onElegido={elegirExistente}
              onPendiente={onCambio}
              onChatOcupado={chatOcupado}
              inicial={{
                telefono: telefono(chat.telefono),
                nombre: chat.nombre ?? '',
                vendedor: chat.vendedor?.sm_id ?? null,
                chatId: chat.chat_id,
              }}
              sugerencias={sugerencias}
            />
          )}
        </>
      ) : (
        <p className={styles.panelNota}>Sin vincular a un cliente.</p>
      )}
    </section>
  );
  const faltaClave = clave && <SinClaveOdoo clave={clave} />;
  const avisos = (error || aviso) && (
    <p className={error ? styles.error : styles.panelAviso} role={error ? 'alert' : 'status'}>
      {error || aviso}
      {deshacer && !error && (
        <button
          type="button"
          className={styles.deshacer}
          disabled={ocupado}
          onClick={() =>
            accion(() => api.delete(`/whatsapp/chats/${chat.chat_id}/vinculo`, { params: { quitar_contacto: true } }), 'Vínculo deshecho')
          }
        >
          Deshacer
        </button>
      )}
    </p>
  );
  const otros = <OtrosChats chats={detalle.otros_chats} onElegir={onElegir} />;
  // Our products the chat names (WhatsApp <-> producto): whoever reads the chat sees them, no product permission needed
  // (owner 2026-12-11); the backend answers them with the chat's own visibility and never a cost.
  const productos = <ProductosMencionados chatId={chat.chat_id} ahora={ahora} version={chat.ultimo_mensaje} />;
  const prestar = detalle.puede_prestar && !familiar && <LendSection key={`${chat.phone_id}-${chat.cust_id}`} chat={chat} />;
  const cerrar = (
    <button type="button" className={styles.panelCerrar} aria-label="Cerrar panel del cliente" onClick={onCerrar}>
      <X size={18} aria-hidden="true" />
    </button>
  );

  if (hoja) {
    // Phone (artboard 02 B): a bottom sheet; a linked customer in tabs Historial / Contacto / Chats (n).
    const tabs = [
      verCompras && { key: 'historial', label: 'Historial' },
      { key: 'contacto', label: 'Contacto' },
      { key: 'chats', label: `Chats (${detalle.otros_chats.length})` },
    ].filter(Boolean);
    const activa = tabs.some((t) => t.key === pestana) ? pestana : tabs[0].key;
    return (
      <div className={`${styles.panel} ${styles.hoja} ${abierto ? styles.panelAbierto : ''}`} id={id} role="dialog" aria-modal="true" aria-label="Cliente" hidden={!abierto} ref={hojaRef} tabIndex={-1} onKeyDown={alTeclear}>
        <span className={styles.agarre} aria-hidden="true" />
        {cerrar}
        {chat.cust_id ? (
          <>
            {cabecera}
            <div
              className={styles.pestanas}
              role="tablist"
              aria-label="Datos del cliente"
              onKeyDown={(e) => {
                // Arrow keys move between tabs (ARIA tabs pattern).
                const paso = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
                if (!paso) return;
                const indice = tabs.findIndex((t) => t.key === activa);
                const siguiente = tabs[(indice + paso + tabs.length) % tabs.length];
                setPestana(siguiente.key);
                e.currentTarget.querySelector(`#${CSS.escape(`${ids}-tab-${siguiente.key}`)}`)?.focus();
              }}
            >
              {tabs.map((t) => (
                <button
                  key={t.key}
                  type="button"
                  role="tab"
                  id={`${ids}-tab-${t.key}`}
                  aria-selected={activa === t.key}
                  aria-controls={`${ids}-tabpanel`}
                  tabIndex={activa === t.key ? 0 : -1}
                  className={`${styles.pestana} ${activa === t.key ? styles.pestanaOn : ''}`}
                  onClick={() => setPestana(t.key)}
                >
                  {t.label}
                </button>
              ))}
            </div>
            <div role="tabpanel" id={`${ids}-tabpanel`} aria-labelledby={`${ids}-tab-${activa}`}>
              {activa === 'historial' && historial}
              {activa === 'contacto' && contacto}
              {activa === 'contacto' && prestar}
              {activa === 'chats' && (detalle.otros_chats.length ? otros : <p className={`${styles.panelNota} ${styles.panelSeccion}`}>Sin otros chats de este cliente.</p>)}
            </div>
          </>
        ) : (
          <>
            {sinVincular}
            {prestar}
            {otros}
          </>
        )}
        {productos}
        {seccionFamiliar}
        {avisos}
        {faltaClave}
      </div>
    );
  }

  return (
    <aside className={`${styles.panel} ${abierto ? styles.panelAbierto : ''}`} id={id} aria-label="Cliente">
      {cerrar}
      {cabecera}
      {contacto}
      {prestar}
      {historial}
      {sinVincular}
      {productos}
      {seccionFamiliar}
      {avisos}
      {faltaClave}
      {otros}
    </aside>
  );
}
