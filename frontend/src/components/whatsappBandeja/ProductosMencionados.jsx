import { useEffect, useId, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../../services/api';
import { usePermisos } from '../../contexts/PermisosContext';
import { cuando, pesos } from './formato';
import styles from './WhatsappBandeja.module.css';

/**
 * Our products the chat mentions (WhatsApp <-> producto, W2): a linked MercadoLibre listing or one of our EANs in its
 * latest messages, each with its ML list price and stock, linking to the product in Tienda (searched by its code), where
 * sellers work; never Publicaciones ML. Without Tienda the name shows without a link. Whoever reads the chat sees it,
 * no product permission needed; nothing is shown while loading, when the chat names no product, or on a 403/404 (the
 * chat is no longer the user's to read). `version` (the chat's last message) reads them again.
 */
export default function ProductosMencionados({ chatId, ahora, version }) {
  const id = useId();
  const { tienePermiso } = usePermisos();
  const veTienda = tienePermiso('productos.ver_tienda');
  const [productos, setProductos] = useState(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let vigente = true;
    // Another chat starts empty: never the previous chat's products.
    setProductos((antes) => (antes?.chatId === chatId ? antes : null));
    setError(false);
    api
      .get(`/whatsapp/chats/${chatId}/productos`)
      // An answer without items reads as none: this section never breaks the panel.
      .then(({ data }) => vigente && setProductos({ chatId, items: Array.isArray(data?.items) ? data.items : [] }))
      .catch((e) => {
        if (!vigente) return;
        const status = e?.response?.status;
        if (status === 403 || status === 404) setProductos({ chatId, items: [] });
        else setError(true);
      });
    return () => {
      vigente = false;
    };
  }, [chatId, version]);

  const items = productos?.chatId === chatId ? productos.items : [];
  if (!error && !items.length) return null;
  return (
    <section className={styles.panelSeccion} aria-labelledby={id}>
      <h3 id={id}>Productos mencionados</h3>
      {error ? (
        <p className={styles.panelNota}>No se pudieron leer los productos mencionados.</p>
      ) : (
        <ul className={styles.productos}>
          {items.map((p) => (
            <li key={p.item_id} className={styles.producto}>
              {veTienda ? (
                <Link className={styles.productoNombre} to={`/tienda?search=${encodeURIComponent(p.codigo)}`}>
                  {p.descripcion || p.codigo}
                </Link>
              ) : (
                <span className={styles.productoNombre}>{p.descripcion || p.codigo}</span>
              )}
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
