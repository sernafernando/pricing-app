import { useCallback, useEffect, useRef, useState } from 'react';
import { Maximize2, Minus, Save, Send, X } from 'lucide-react';
import api from '../../services/api';
import ComposeAttachments from './ComposeAttachments';
import ComposeEditor from './ComposeEditor';
import EditorFirma from './EditorFirma';
import RecipientsInput from './RecipientsInput';
import TemplatePicker from './TemplatePicker';
import { errorApi } from './errorApi';
import { addressesOf, isValidAddress, recipientsError, recipientsField } from './recipients';
import { asFields, mailData } from './knownFields';
import useMailText from './useMailText';
import DataPanel from '../textVariables/DataPanel';
import FloatingVariables from '../textVariables/FloatingVariables';
import NotRead from '../textVariables/NotRead';
import useVariables from '../textVariables/useVariables';
import { today } from '../textVariables/variables';
import { useAuthStore } from '../../store/authStore';
import styles from './Mail.module.css';
import estilosFirma from './Firma.module.css';
import estilosPlantilla from './Templates.module.css';

// Same logo and text: how a reopened draft finds which of the offered signatures it was saved with.
const mismaFirma = (a, b) => Boolean(a && b) && (a.logo_url || null) === (b.logo_url || null) && a.contenido === b.contenido;

// CRM → Mail: write a new mail, a reply (`inicial` prefilled) or one of my drafts (`inicial.borrador_id`). A window
// with its own header: ComposeWindow floats it over every page. `onMinimize(bool)`: the window can shrink to its header,
// and an error brings it back. `onState({unsaved, busy})`: whether closing it now would lose something, and
// whether a send or a save is in progress. `onSaved(draftId)`: a draft was saved.
// Sending needs mail.escribir; the parent shows this only then. Saving a draft only needs mail.ver.
export default function Redactar({
  buzones,
  inicial,
  onCerrar,
  onEnviado,
  puedeEnviar = true,
  titulo = 'Nuevo mail',
  minimized = false,
  onMinimize,
  onState,
  onSaved,
}) {
  const [buzonId, setBuzonId] = useState(inicial.buzon_id ?? buzones[0]?.id ?? '');
  const [para, setPara] = useState(() => recipientsField(inicial.para));
  const [cc, setCc] = useState(() => recipientsField(inicial.cc));
  const [bcc, setBcc] = useState(() => recipientsField(inicial.bcc));
  const agregadas = [para, cc, bcc].flatMap((campo) => campo.addresses);
  const [borradorId, setBorradorId] = useState(inicial.borrador_id ?? null);
  const [ocupado, setOcupado] = useState(false);
  const [mensaje, setMensaje] = useState(null);
  // Files only travel with the send (multipart); a draft does not keep them, so saving one waits until they are gone.
  const [archivos, setArchivos] = useState([]);
  // After sending: the customer's unanswered WhatsApp chats, offered to be marked (owner 14/12: never automatic).
  const [chats, setChats] = useState([]);
  const respuesta = inicial.en_respuesta_a ?? null;
  const [sending, setSending] = useState(false);
  // The variables (owner 17/12: as the RRHH sanctions; 30/12: "{" anywhere, and the users' own). The recipient's are of
  // the first Para address; what is changed for it stays for the next mails.
  const [picked, setPicked] = useState({}); // address → the suggestion picked, which already says who it is
  const [first] = para.addresses;
  const address = first && isValidAddress(first) ? first.toLowerCase() : '';
  const myName = useAuthStore((state) => state.user?.nombre);
  const from = buzones.find((b) => b.id === Number(buzonId))?.direccion;
  const vars = useVariables('/mail/text-values', (who) => mailData({ ...who, to: first, person: picked[first], from, myName, today: today() }), address);
  const mail = useMailText({ vars, initial: inicial, isReply: Boolean(respuesta), isDraft: Boolean(inicial.borrador_id), paused: sending });
  // S3: the formatted body (HTML), only while the message has formatting. It travels with the send; a draft keeps
  // only the plain text `cuerpo`.
  const { subject: { text: asunto }, body: { text: cuerpo, html: bodyHtml }, box } = mail;
  const { reload } = vars;
  useEffect(() => { if (mail.choosing) reload(); }, [mail.choosing, reload]); // somebody else may have changed one
  const { ref: subjectBox } = mail.subject;
  const [inSubject, setInSubject] = useState(false);
  const atSubject = useCallback(() => subjectBox.current.getBoundingClientRect(), [subjectBox]);
  const [signatureEdits, setSignatureEdits] = useState(0); // by hand: the one that loads with the mail is not a change
  const written = JSON.stringify([para, cc, bcc, asunto, cuerpo, signatureEdits]);
  const [saved, setSaved] = useState(written); // as it was opened, or as the draft was last saved
  const [sent, setSent] = useState(false);
  const [failed, setFailed] = useState(false); // a send or a save that did not go: there is something to lose, even as it was opened
  const unsaved = !sent && (failed || written !== saved || Boolean(bodyHtml) || archivos.length > 0);
  useEffect(() => onState?.({ unsaved, busy: ocupado }), [unsaved, ocupado, onState]);
  // The signature (handoffs/mail-firmas-tarea.md): the mailbox's options, which one is chosen and its text, editable
  // here before sending. `firma` stays undefined until the options arrive: until then the mail goes as before.
  const [opciones, setOpciones] = useState(null);
  const [elegida, setElegida] = useState('propia');
  const [firma, setFirma] = useState(undefined);
  const [versionFirma, setVersionFirma] = useState(0); // remounts the signature editor when its text is replaced
  // A draft's signature that is neither mine nor the mailbox's as they are now (edited before saving): one more choice.
  const [firmaBorrador, setFirmaBorrador] = useState(null);
  // A draft reopens with the signature it was saved with (null: none), only the first time its options load.
  const firmaDelBorrador = useRef(Object.prototype.hasOwnProperty.call(inicial, 'firma'));

  useEffect(() => {
    if (!buzonId) return undefined;
    let vigente = true;
    api
      .get('/mail/firmas/opciones', { params: { buzon_id: Number(buzonId) } })
      .then(({ data }) => {
        if (!vigente || !data?.propia) return; // no options: the mail goes without a signature, as before
        setOpciones(data);
        if (firmaDelBorrador.current) {
          firmaDelBorrador.current = false;
          const guardada = inicial.firma ?? null;
          const elegidaGuardada = !guardada
            ? 'ninguna'
            : ['buzon', 'propia'].find((clave) => mismaFirma(data[clave], guardada)) ?? 'borrador';
          if (elegidaGuardada === 'borrador') setFirmaBorrador(guardada);
          setElegida(elegidaGuardada);
          setFirma(guardada);
        } else {
          setElegida(data.predeterminada);
          setFirma(data[data.predeterminada] ?? null);
        }
        setVersionFirma((v) => v + 1);
      })
      .catch(() => {}); // without options the mail goes without a signature, as before
    return () => {
      vigente = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reload only when the mailbox changes
  }, [buzonId]);

  const elegirFirma = (valor) => {
    setSignatureEdits((n) => n + 1);
    setElegida(valor);
    if (valor === 'ninguna') setFirma(null);
    else setFirma(valor === 'borrador' ? firmaBorrador : opciones[valor]);
    setVersionFirma((v) => v + 1);
  };

  const contenido = () => ({
    para: addressesOf(para),
    cc: addressesOf(cc),
    bcc: addressesOf(bcc),
    asunto,
    cuerpo,
    ...(firma !== undefined ? { firma } : {}),
  });
  const formatPayload = bodyHtml ? { cuerpo_html: bodyHtml } : {};

  // Sending or saving waits until every address is right: the API refuses the whole mail for a wrong one.
  const conDestinatarios = (accion) => {
    const error = recipientsError({ Para: para, CC: cc, CCO: bcc });
    if (error) setMensaje({ tipo: 'error', texto: error });
    else correr(accion);
  };

  const correr = async (accion) => {
    setOcupado(true);
    setMensaje(null);
    try {
      await accion();
    } catch (err) {
      setMensaje({ tipo: 'error', texto: errorApi(err, 'No se pudo completar') });
      onMinimize?.(false);
    } finally {
      setSending(false);
      setOcupado(false);
    }
  };

  const guardar = () =>
    conDestinatarios(async () => {
      setFailed(true); // until it is saved
      let id = borradorId;
      if (id) {
        await api.put(`/mail/borradores/${id}`, contenido());
      } else {
        const cuerpoBorrador = { buzon_id: Number(buzonId), ...contenido() };
        if (respuesta) cuerpoBorrador.en_respuesta_a = respuesta;
        const { data } = await api.post('/mail/borradores', cuerpoBorrador);
        id = data.id;
        setBorradorId(id);
      }
      setSaved(written);
      setFailed(false);
      onSaved?.(id);
      setMensaje({ tipo: 'ok', texto: 'Borrador guardado' });
    });

  // Without files, JSON to /mail/enviar as always; with them, the same data as `datos` plus each file.
  const mandar = (datos) => {
    if (archivos.length === 0) return api.post('/mail/enviar', datos);
    const formulario = new FormData();
    formulario.append('datos', JSON.stringify(datos));
    archivos.forEach((archivo) => formulario.append('archivos', archivo));
    return api.post('/mail/enviar-con-adjuntos', formulario);
  };

  // Listed as they are now, not when it was asked: "Enviar igual" (the braces may be meant) lets through only what is read.
  const warnsPending = mensaje?.tipo === 'pending' && mail.pending.length > 0;
  // The same with what was not read: a yes is for what it said then.
  const doubt = JSON.stringify([box.unsure.fields, box.unsure.values, address]);
  const [accepted, setAccepted] = useState(null);
  const held = mensaje?.tipo === 'unsure';

  const enviar = ({ withPending = false, asItReads = accepted === doubt } = {}) => {
    if (box.isUnsure && !asItReads) {
      setMensaje({ tipo: 'unsure' });
      return;
    }
    if (mail.pending.length > 0 && !withPending) {
      setMensaje({ tipo: 'pending' });
      return;
    }
    conDestinatarios(async () => {
      let data;
      setSending(true);
      setFailed(true); // until the server says it left
      if (borradorId) {
        await api.put(`/mail/borradores/${borradorId}`, contenido());
        ({ data } = await mandar({ borrador_id: borradorId, ...formatPayload }));
      } else {
        ({ data } = await mandar({
          buzon_id: Number(buzonId),
          ...contenido(),
          ...formatPayload,
          en_respuesta_a: respuesta,
        }));
      }
      setSent(true);
      mail.keep();
      setArchivos([]);
      setMensaje(
        data.copia_en_enviados
          ? { tipo: 'ok', texto: 'Enviado' }
          : { tipo: 'ok', texto: 'Enviado, pero no se pudo guardar la copia en Enviados del servidor' },
      );
      setChats((data.whatsapp_sin_responder || []).map((c) => ({ ...c, marcado: false })));
      onEnviado(data);
    });
  };

  const marcarContactado = (chat) =>
    correr(async () => {
      await api.put(`/crm/actividad/${chat.fecha}/items/whatsapp/${chat.chat_id}`, { tipo: 'contactado_mail' });
      setChats((lista) => lista.map((c) => (c.chat_id === chat.chat_id && c.fecha === chat.fecha ? { ...c, marcado: true } : c)));
    });

  return (
    <form className={styles.redactar} onSubmit={(e) => e.preventDefault()} aria-label="Redactar mail" data-minimized={minimized}>
      <div className={styles.redactarCabecera}>
        <span className={styles.redactarTitulo} onClick={minimized ? () => onMinimize(false) : undefined}>
          {asunto.trim() || titulo}
        </span>
        {onMinimize && (
          <button
            type="button"
            className={styles.botonIconoFantasma}
            aria-label={minimized ? 'Restaurar' : 'Minimizar'}
            onClick={() => onMinimize(!minimized)}
          >
            {minimized ? <Maximize2 size={16} /> : <Minus size={16} />}
          </button>
        )}
        <button type="button" className={styles.botonIconoFantasma} aria-label="Cerrar" disabled={ocupado} onClick={onCerrar}>
          <X size={16} />
        </button>
      </div>
      {/* Locked from Enviar on: what is typed during a send would not go out. A failed one unlocks it. `inert` as text,
          React 18 does not know it as a boolean. */}
      <div className={styles.redactarCampos} inert={sending || sent ? '' : undefined}>
        <label className={styles.linea}>
          <span className={styles.lineaEtiqueta}>Desde</span>
          <select
            aria-label="Desde"
            className={styles.lineaSelect}
            value={buzonId}
            disabled={Boolean(borradorId || respuesta)}
            onChange={(e) => setBuzonId(e.target.value)}
          >
            {buzones.map((b) => (
              <option key={b.id} value={b.id}>
                {b.direccion}
              </option>
            ))}
          </select>
        </label>
        <RecipientsInput
          label="Para"
          value={para}
          onChange={setPara}
          alreadyAdded={agregadas}
          onPick={(s) => setPicked((p) => ({ ...p, [s.direccion]: s }))}
        />
        <RecipientsInput label="CC" value={cc} onChange={setCc} alreadyAdded={agregadas} />
        <RecipientsInput label="CCO" value={bcc} onChange={setBcc} alreadyAdded={agregadas} />
        <label className={styles.linea}>
          <span className={styles.lineaEtiqueta}>Asunto</span>
          <input
            ref={subjectBox}
            aria-label="Asunto"
            {...mail.subject.activeOption}
            className={styles.lineaInput}
            value={asunto}
            onChange={mail.subject.onChange}
            onSelect={mail.subject.onSelect}
            onKeyDown={mail.subject.onKeyDown}
            onFocus={() => setInSubject(true)}
            onBlur={() => setInSubject(false)}
          />
        </label>
        {inSubject && <FloatingVariables box={mail.subject} at={atSubject} />}
        {/* The message and its signature scroll together, so the footer's Enviar always stays in view. */}
        <div className={estilosFirma.desplazable}>
          <TemplatePicker mail={mail} vars={vars} />
          <div className={`${estilosPlantilla.message} ${estilosFirma.crece}`}>
            {box.rows.length > 0 && (
              <div className={estilosPlantilla.fields}>
                <DataPanel box={box} disabled={sending} note={para.addresses.length > 1 && address ? `Son los datos de ${first}, la primera de Para.` : null} />
              </div>
            )}
            <div className={`${styles.cuerpoRedactar} ${estilosPlantilla.body}`}>
              <ComposeEditor
                initialText={inicial.cuerpo || ''}
                handle={mail.body.ref}
                variables={mail.body.variables}
                onChange={mail.body.onChange}
              />
            </div>
          </div>
          {opciones && firma !== undefined && (
            <div className={estilosFirma.redactar}>
              <label className={estilosFirma.redactarLinea}>
                <span className={estilosFirma.redactarEtiqueta}>Firma</span>
                <select
                  aria-label="Firma"
                  className={estilosFirma.redactarSelect}
                  value={elegida}
                  onChange={(e) => elegirFirma(e.target.value)}
                >
                  {firmaBorrador && <option value="borrador">Firma del borrador</option>}
                  <option value="propia">Mi firma</option>
                  {opciones.general && opciones.buzon && <option value="buzon">Firma de la casilla</option>}
                  <option value="ninguna">Sin firma</option>
                </select>
              </label>
              {firma && (
                <EditorFirma
                  key={versionFirma}
                  valor={firma}
                  onTexto={(texto) => {
                    setSignatureEdits((n) => n + 1);
                    setFirma((f) => ({ ...f, contenido: texto }));
                  }}
                />
              )}
            </div>
          )}
        </div>
        <ComposeAttachments archivos={archivos} onCambiar={setArchivos} deshabilitado={ocupado} />
      </div>
      {(archivos.length > 0 || bodyHtml) && (
        <div className={styles.avisos}>
          {archivos.length > 0 && (
            <span className={styles.secundario}>
              Los adjuntos no se guardan en el borrador: enviá el mail o quitalos para guardarlo.
            </span>
          )}
          {bodyHtml && (
            <span className={styles.secundario}>
              El formato no se guarda en el borrador: se guarda solo el texto. Al enviar, el mail sale con formato.
            </span>
          )}
        </div>
      )}
      {box.isUnsure && (held || box.unsure.failed) && (
        <div className={styles.avisos}>
          <NotRead box={box} held={held} where={first ? `en los mails a ${first}` : 'en tus mensajes'} onSend={() => { setAccepted(doubt); enviar({ asItReads: true }); }} />
        </div>
      )}
      {(mensaje?.tipo === 'error' || warnsPending || chats.length > 0) && (
        <div className={styles.avisos}>
          {mensaje?.tipo === 'error' && (
            <div role="alert" className={styles.error}>
              {mensaje.texto}
            </div>
          )}
          {warnsPending && (
            <div role="alert" className={styles.error}>
              Completá o borrá estos campos: {asFields(mail.pending)}
              <button type="button" className={styles.botonFantasma} disabled={ocupado} onClick={() => enviar({ withPending: true })}>
                Enviar igual
              </button>
            </div>
          )}
          {chats.length > 0 && (
            <div className={styles.whatsapp}>
              <span>Este cliente tiene un WhatsApp sin responder. ¿Marcarlo como Contactado por mail?</span>
              {chats.map((c) => (
                <div key={`${c.chat_id}-${c.fecha}`} className={styles.whatsappFila}>
                  <span className={styles.secundario}>
                    {c.contacto || 'Chat'} · {c.fecha}
                  </span>
                  {c.marcado ? (
                    <span className={styles.secundario}>Marcado como Contactado por mail</span>
                  ) : (
                    <button type="button" className={styles.boton} disabled={ocupado} onClick={() => marcarContactado(c)}>
                      Marcar como Contactado por mail
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
      <div className={styles.redactarPie}>
        {puedeEnviar && (
          <button type="button" className={styles.botonPrimario} disabled={ocupado || sent} onClick={() => enviar()}>
            <Send size={14} /> Enviar
          </button>
        )}
        <button
          type="button"
          className={styles.botonFantasma}
          disabled={ocupado || sent || archivos.length > 0}
          onClick={guardar}
        >
          <Save size={14} /> Guardar borrador
        </button>
        {mensaje?.tipo === 'ok' && (
          <span role="status" className={styles.estado}>
            {mensaje.texto}
          </span>
        )}
      </div>
    </form>
  );
}
