import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Inbox, Mail, Send } from 'lucide-react';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import styles from './Mail.module.css';

const fecha = (iso) => (iso ? new Date(iso).toLocaleDateString('es-AR') : '');

// The "Mails" section of a customer, supplier or opportunity ficha: the linked mail of MY mailboxes (mail.ver).
// `filtro` is { cliente_cust_id } or { proveedor_id }.
export default function MailVinculados({ filtro }) {
  const { tienePermiso } = usePermisos();
  const puede = tienePermiso('mail.ver');
  const clave = JSON.stringify(filtro);
  const [mensajes, setMensajes] = useState(null);

  useEffect(() => {
    if (!puede) return undefined;
    let vigente = true; // a slow answer for a previous ficha must not overwrite this one
    api
      .get('/mail/mensajes', { params: { ...JSON.parse(clave), limit: 20 } })
      .then(({ data }) => vigente && setMensajes(data.mensajes))
      .catch(() => vigente && setMensajes([]));
    return () => {
      vigente = false;
    };
  }, [puede, clave]);

  if (!puede || mensajes === null) return null;
  return (
    <section className={styles.vinculados} aria-label="Mails">
      <h3>
        <Mail size={16} /> Mails
      </h3>
      {mensajes.length === 0 ? (
        <p className={styles.vacio}>No hay mails vinculados en tus buzones.</p>
      ) : (
        <ul>
          {mensajes.map((m) => (
            <li key={m.id}>
              <Link to={`/mail?mensaje=${m.id}`}>
                {m.entrante ? <Inbox size={12} /> : <Send size={12} />} {m.asunto || '(sin asunto)'}
              </Link>
              <span className={styles.secundario}>
                {m.contraparte} · {fecha(m.fecha)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
