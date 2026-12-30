import { useEffect, useState } from 'react';
import api from '../../services/api';
import { useDebounce } from '../../hooks/useDebounce';
import SinClaveOdoo from '../clientes/SinClaveOdoo';
import { sinClaveDe } from '../clientes/claveOdoo';
import styles from './ClienteContacto.module.css';

// The API's error envelope is `{error: {code, message}}` (app/core/exceptions.py).
const motivo = (error) => {
  const data = error?.response?.data;
  return data?.error?.message || data?.detail || 'No se pudo vincular. Probá de nuevo.';
};

/**
 * Linker A (WAHA stage 1 PR3, owner L13, L19): from a customer's detail, search the WhatsApp chat numbers not linked
 * yet by digits or WhatsApp contact name, and link one with a click (`whatsapp.vincular`, checked by the caller).
 * Linked numbers stop appearing. The answer carries the customer's contacts, handed to `onChange`.
 */
export default function VincularWhatsapp({ cust, onChange }) {
  const [q, setQ] = useState('');
  const buscado = useDebounce(q.trim(), 300);
  const [numeros, setNumeros] = useState(null);
  const [error, setError] = useState(null);
  const [clave, setClave] = useState(null); // refused: no Odoo key of their own
  const [aviso, setAviso] = useState(null);
  const [vinculando, setVinculando] = useState(null);

  useEffect(() => {
    if (!buscado) {
      setNumeros(null);
      return undefined;
    }
    let vigente = true;
    api
      .get('/whatsapp/numeros', { params: { q: buscado } })
      .then(({ data }) => {
        if (!vigente) return;
        setNumeros(data);
        setError(null);
      })
      .catch((e) => vigente && setError(motivo(e)));
    return () => {
      vigente = false;
    };
  }, [buscado]);

  const vincular = async (n) => {
    setVinculando(n.chat_id);
    setError(null);
    setClave(null);
    setAviso(null);
    try {
      const { data } = await api.post(`/whatsapp/chats/${n.chat_id}/vincular`, { cust_id: Number(cust) });
      onChange(data.cliente);
      setNumeros((actuales) => actuales?.filter((x) => x.chat_id !== n.chat_id) ?? null);
      setAviso(`Chat +${n.telefono} vinculado`);
    } catch (e) {
      const falta = sinClaveDe(e);
      if (falta) setClave(falta);
      else setError(motivo(e));
    } finally {
      setVinculando(null);
    }
  };

  return (
    <div className={styles.whatsapp}>
      <h5>Vincular un chat de WhatsApp</h5>
      <input
        type="search"
        aria-label="Buscar número o nombre de WhatsApp"
        className={styles.control}
        placeholder="Número o nombre de WhatsApp"
        value={q}
        maxLength={100}
        onChange={(e) => setQ(e.target.value)}
      />
      {numeros && numeros.length === 0 && <p className={styles.vacio}>Ningún número sin vincular coincide</p>}
      {numeros && numeros.length > 0 && (
        <ul aria-label="Números sin vincular" className={styles.lista}>
          {numeros.map((n) => (
            <li key={n.chat_id}>
              <span>{`+${n.telefono} · ${n.nombre ?? 'Sin nombre'}`}</span>
              {n.estado === 'prospecto' && <span className={styles.fuente}>Prospecto</span>}
              <button
                type="button"
                className="btn-tesla outline-subtle-primary sm"
                aria-label={`Vincular +${n.telefono}`}
                disabled={vinculando != null}
                onClick={() => vincular(n)}
              >
                Vincular
              </button>
            </li>
          ))}
        </ul>
      )}
      {aviso && (
        <p role="status" className={styles.nota}>
          {aviso}
        </p>
      )}
      {clave && <SinClaveOdoo clave={clave} />}
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </div>
  );
}
