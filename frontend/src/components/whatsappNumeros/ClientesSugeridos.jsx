import { useEffect, useId, useState } from 'react';
import api from '../../services/api';
import { nombreCliente } from './nombreCliente';
import styles from './BuscarCliente.module.css';

const DATOS = { TELEFONO: 'teléfono', CUIT: 'CUIT', DNI: 'DNI' };

/**
 * The existing customers a chat's number may be (`GET /whatsapp/chats/{id}/suggested-customers`), above the search,
 * each with the data it matches by. All of them; the person picks one, as in the search. Nothing is shown without a
 * match; a failed read is said, never taken as "no match".
 */
export default function ClientesSugeridos({ chatId, onElegir, ocupado, enHoja }) {
  const tituloId = useId();
  const [clientes, setClientes] = useState([]);
  const [error, setError] = useState(false);

  useEffect(() => {
    let vigente = true;
    api
      .get(`/whatsapp/chats/${chatId}/suggested-customers`)
      .then(({ data }) => vigente && setClientes(data))
      .catch(() => vigente && setError(true));
    return () => {
      vigente = false;
    };
  }, [chatId]);

  if (error) {
    return (
      <p className={`${styles.sugeridos} ${styles.ayuda}`}>
        No se pudo ver si ya hay clientes que coincidan con este chat. Buscalo abajo.
      </p>
    );
  }
  if (!clientes.length) return null;
  return (
    <section className={styles.sugeridos} aria-labelledby={tituloId}>
      <h4 id={tituloId} className={styles.etiqueta}>
        {clientes.length === 1 ? 'Puede ser este cliente' : `Puede ser uno de estos ${clientes.length} clientes`}
      </h4>
      <ul className={styles.resultados}>
        {clientes.map((c) => (
          <li key={c.cust_id}>
            <span className={styles.cliente}>
              <strong>{nombreCliente(c)}</strong>
              <small>{[c.cust_taxnumber, c.cust_address, c.cust_city].filter(Boolean).join(' · ')}</small>
              <span className={styles.coincide}>
                Coincide por {c.por.map((p) => `${DATOS[p.dato]} ${p.valor}`).join(' y ')}
              </span>
            </span>
            <button
              type="button"
              className={enHoja ? 'btn-tesla ghost sm' : 'btn-tesla outline-subtle-primary sm'}
              aria-label={`Elegir ${nombreCliente(c)}, sugerido`}
              disabled={ocupado}
              onClick={() => onElegir(c)}
            >
              Elegir
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
