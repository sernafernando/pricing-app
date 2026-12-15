import { useState } from 'react';
import { Save, Send, X } from 'lucide-react';
import api from '../../services/api';
import { errorApi } from './errorApi';
import styles from './Mail.module.css';

const lista = (texto) =>
  texto
    .split(/[,;\s]+/)
    .map((d) => d.trim())
    .filter(Boolean);

// CRM → Mail: write a new mail, a reply (`inicial` prefilled) or one of my drafts (`inicial.borrador_id`). A window
// with its own header and close: the Mail page docks it bottom-right, and the floating dock that comes next reuses it.
// Sending needs mail.escribir; the parent shows this only then. Saving a draft only needs mail.ver.
export default function Redactar({ buzones, inicial, onCerrar, onEnviado, puedeEnviar = true, titulo = 'Nuevo mail' }) {
  const [buzonId, setBuzonId] = useState(inicial.buzon_id ?? buzones[0]?.id ?? '');
  const [para, setPara] = useState((inicial.para || []).join(', '));
  const [cc, setCc] = useState((inicial.cc || []).join(', '));
  const [asunto, setAsunto] = useState(inicial.asunto || '');
  const [cuerpo, setCuerpo] = useState(inicial.cuerpo || '');
  const [borradorId, setBorradorId] = useState(inicial.borrador_id ?? null);
  const [ocupado, setOcupado] = useState(false);
  const [mensaje, setMensaje] = useState(null);
  // After sending: the customer's unanswered WhatsApp chats, offered to be marked (owner 14/12: never automatic).
  const [chats, setChats] = useState([]);
  const respuesta = inicial.en_respuesta_a ?? null;

  const contenido = () => ({ para: lista(para), cc: lista(cc), asunto, cuerpo });

  const correr = async (accion) => {
    setOcupado(true);
    setMensaje(null);
    try {
      await accion();
    } catch (err) {
      setMensaje({ tipo: 'error', texto: errorApi(err, 'No se pudo completar') });
    } finally {
      setOcupado(false);
    }
  };

  const guardar = () =>
    correr(async () => {
      if (borradorId) {
        await api.put(`/mail/borradores/${borradorId}`, contenido());
      } else {
        const cuerpoBorrador = { buzon_id: Number(buzonId), ...contenido() };
        if (respuesta) cuerpoBorrador.en_respuesta_a = respuesta;
        const { data } = await api.post('/mail/borradores', cuerpoBorrador);
        setBorradorId(data.id);
      }
      setMensaje({ tipo: 'ok', texto: 'Borrador guardado' });
    });

  const enviar = () =>
    correr(async () => {
      let data;
      if (borradorId) {
        await api.put(`/mail/borradores/${borradorId}`, contenido());
        ({ data } = await api.post('/mail/enviar', { borrador_id: borradorId }));
      } else {
        ({ data } = await api.post('/mail/enviar', {
          buzon_id: Number(buzonId),
          ...contenido(),
          en_respuesta_a: respuesta,
        }));
      }
      setMensaje(
        data.copia_en_enviados
          ? { tipo: 'ok', texto: 'Enviado' }
          : { tipo: 'ok', texto: 'Enviado, pero no se pudo guardar la copia en Enviados del servidor' },
      );
      setChats((data.whatsapp_sin_responder || []).map((c) => ({ ...c, marcado: false })));
      onEnviado(data);
    });

  const marcarContactado = (chat) =>
    correr(async () => {
      await api.put(`/crm/actividad/${chat.fecha}/items/whatsapp/${chat.chat_id}`, { tipo: 'contactado_mail' });
      setChats((lista) => lista.map((c) => (c.chat_id === chat.chat_id && c.fecha === chat.fecha ? { ...c, marcado: true } : c)));
    });

  return (
    <form className={styles.redactar} onSubmit={(e) => e.preventDefault()} aria-label="Redactar mail">
      <div className={styles.redactarCabecera}>
        <span className={styles.redactarTitulo}>{asunto.trim() || titulo}</span>
        <button type="button" className={styles.botonIconoFantasma} aria-label="Cerrar" onClick={onCerrar}>
          <X size={16} />
        </button>
      </div>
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
      <label className={styles.linea}>
        <span className={styles.lineaEtiqueta}>Para</span>
        <input aria-label="Para" className={styles.lineaInput} value={para} onChange={(e) => setPara(e.target.value)} />
      </label>
      <label className={styles.linea}>
        <span className={styles.lineaEtiqueta}>CC</span>
        <input aria-label="CC" className={styles.lineaInput} value={cc} onChange={(e) => setCc(e.target.value)} />
      </label>
      <label className={styles.linea}>
        <span className={styles.lineaEtiqueta}>Asunto</span>
        <input aria-label="Asunto" className={styles.lineaInput} value={asunto} onChange={(e) => setAsunto(e.target.value)} />
      </label>
      <div className={styles.cuerpoRedactar}>
        <textarea
          aria-label="Mensaje"
          className={styles.cuerpoTextarea}
          value={cuerpo}
          onChange={(e) => setCuerpo(e.target.value)}
        />
      </div>
      {(mensaje?.tipo === 'error' || chats.length > 0) && (
        <div className={styles.avisos}>
          {mensaje?.tipo === 'error' && (
            <div role="alert" className={styles.error}>
              {mensaje.texto}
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
          <button type="button" className={styles.botonPrimario} disabled={ocupado} onClick={enviar}>
            <Send size={14} /> Enviar
          </button>
        )}
        <button type="button" className={styles.botonFantasma} disabled={ocupado} onClick={guardar}>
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
