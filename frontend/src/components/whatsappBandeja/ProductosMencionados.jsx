import { useEffect, useId, useState } from 'react';
import api from '../../services/api';
import { cuando, pesos } from './formato';
import styles from './WhatsappBandeja.module.css';

/**
 * Our products the chat mentions (WhatsApp <-> producto, W2): a linked MercadoLibre listing or one of our EANs in its
 * latest messages, each with its ML list price and stock, linking to the product in Publicaciones ML. The caller shows
 * it only with `productos.ver`; nothing is shown while loading or when the chat names no product.
 */
export default function ProductosMencionados({ chatId, ahora }) {
  const id = useId();
  const [productos, setProductos] = useState(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let vigente = true;
    api
      .get(`/whatsapp/chats/${chatId}/productos`)
      .then(({ data }) => vigente && setProductos(data.items))
      .catch(() => vigente && setError(true));
    return () => {
      vigente = false;
    };
  }, [chatId]);

  if (!error && !productos?.length) return null;
  return (
    <section className={styles.panelSeccion} aria-labelledby={id}>
      <h3 id={id}>Productos mencionados</h3>
      {error ? (
        <p className={styles.panelNota}>No se pudieron leer los productos mencionados.</p>
      ) : (
        <ul className={styles.productos}>
          {productos.map((p) => (
            <li key={p.item_id} className={styles.producto}>
              <a className={styles.productoNombre} href={`/ml-publicaciones?vista=producto&prod=${p.item_id}`}>
                {p.descripcion || p.codigo}
              </a>
              <span className={styles.panelNota}>
                {p.codigo}
                {p.mlas.length > 0 && ` · ${p.mlas.join(', ')}`}
              </span>
              <span className={styles.productoDatos}>
                <strong>{p.precio_lista_ml == null ? 'Sin precio' : pesos(p.precio_lista_ml)}</strong>
                <span>Stock {p.stock ?? 0}</span>
              </span>
              <span className={styles.panelNota}>
                {p.menciones} {p.menciones === 1 ? 'mensaje' : 'mensajes'} · {cuando(p.ultima_mencion, ahora)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
