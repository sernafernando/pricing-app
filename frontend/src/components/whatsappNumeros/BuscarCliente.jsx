import { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import api from '../../services/api';
import { useDebounce } from '../../hooks/useDebounce';
import ClientesSugeridos from './ClientesSugeridos';
import { nombreCliente } from './nombreCliente';
import resaltar from './resaltar';
import styles from './BuscarCliente.module.css';

const LIMITE = 10;
const encontrados = (n) => (n === 1 ? '1 cliente encontrado' : `${n} clientes encontrados`);

/**
 * The customer search of one number (`GET /whatsapp/clientes`, gated by `whatsapp.vincular`; the same search as the
 * Clientes list: DNI, CUIT, name, address, code). Artboard 03 (`columnas`): the search and its hints on the left, the
 * results on the right with their count and the matched text highlighted. Artboard 04 (`hoja`): one column, inside
 * the phone's bottom sheet, which already carries the number as its title. Before any search, the customers the chat
 * itself suggests (`ClientesSugeridos`).
 */
export default function BuscarCliente({ chatId, telefono, onElegir, ocupado, variante = 'columnas' }) {
  const [q, setQ] = useState('');
  const buscado = useDebounce(q.trim(), 300);
  const [clientes, setClientes] = useState(null);

  useEffect(() => {
    if (buscado.length < 2) {
      setClientes(null);
      return undefined;
    }
    let vigente = true;
    api
      .get('/whatsapp/clientes', { params: { q: buscado, limit: LIMITE } })
      .then(({ data }) => vigente && setClientes(data))
      .catch(() => vigente && setClientes([]));
    return () => {
      vigente = false;
    };
  }, [buscado]);

  const enHoja = variante === 'hoja';
  const nota = `Al elegir, el chat queda vinculado y el número se agrega a los teléfonos del cliente.${enHoja ? ' Se puede deshacer.' : ''}`;

  return (
    <div className={enHoja ? styles.hoja : styles.columnas}>
      <ClientesSugeridos key={chatId} chatId={chatId} onElegir={onElegir} ocupado={ocupado} enHoja={enHoja} />
      <div className={styles.izquierda}>
        {enHoja ? (
          <p className={styles.etiqueta}>Buscar cliente</p>
        ) : (
          <>
            <h3 className={styles.titulo}>
              Vincular <span className={styles.mono}>{telefono}</span>
            </h3>
            <p className={styles.ayuda}>Mismo buscador que Clientes: DNI, CUIT, nombre, dirección o código. Desde 2 letras.</p>
          </>
        )}
        <div className={styles.campo}>
          <input
            type="search"
            aria-label="Buscar cliente por DNI, CUIT, nombre, dirección o código"
            className={styles.control}
            placeholder="DNI, CUIT, nombre, dirección o código"
            value={q}
            maxLength={100}
            onChange={(e) => setQ(e.target.value)}
          />
          {q && (
            <button type="button" className={styles.limpiar} aria-label="Borrar búsqueda" onClick={() => setQ('')}>
              <X size={14} aria-hidden="true" />
            </button>
          )}
        </div>
        {!enHoja && <p className={styles.ayuda}>{nota}</p>}
      </div>

      <div className={styles.derecha}>
        {clientes === null && !enHoja && <p className={styles.vacio}>Escribí al menos 2 letras para buscar.</p>}
        {clientes && clientes.length === 0 && <p className={styles.vacio}>Ningún cliente coincide</p>}
        {clientes && clientes.length > 0 && (
          <>
            <p className={styles.cabecera}>
              {enHoja ? (
                <span>{`${encontrados(clientes.length)} · tocá uno para vincularlo`}</span>
              ) : (
                <>
                  <span>{encontrados(clientes.length)}</span>
                  <span>{`máx. ${LIMITE}`}</span>
                </>
              )}
            </p>
            <ul className={styles.resultados} aria-label="Clientes encontrados">
              {clientes.map((c) => (
                <li key={c.cust_id}>
                  <span className={styles.cliente}>
                    <strong>{resaltar(nombreCliente(c), buscado)}</strong>
                    <small>{resaltar([c.cust_taxnumber, c.cust_address, c.cust_city].filter(Boolean).join(' · '), buscado)}</small>
                  </span>
                  <button
                    type="button"
                    className={enHoja ? 'btn-tesla ghost sm' : 'btn-tesla outline-subtle-primary sm'}
                    aria-label={`Elegir ${nombreCliente(c)}`}
                    disabled={ocupado}
                    onClick={() => onElegir(c)}
                  >
                    Elegir
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
        {enHoja && <p className={styles.ayuda}>{nota}</p>}
      </div>
    </div>
  );
}
