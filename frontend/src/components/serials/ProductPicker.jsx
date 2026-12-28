import { useEffect, useState } from 'react';
import { useDebounce } from '../../hooks/useDebounce';
import page from '../../pages/VentaFueraPedidos.module.css';
import api from '../../services/api';
import SearchInput from '../SearchInput';
import { mensajeError } from '../ventasFueraPdf/formato';
import { units } from './format';
import styles from './Serials.module.css';

/** The product all the serials of a file are of: only the ones with units without serial. */
export default function ProductPicker({ onPick }) {
  const [text, setText] = useState('');
  const [answer, setAnswer] = useState({ products: null, error: null });
  const query = useDebounce(text, 300).trim();

  useEffect(() => {
    let current = true;
    api
      .get('/serial-units/products', { params: query ? { q: query } : {} })
      .then(({ data }) => current && setAnswer({ products: data, error: null }))
      .catch((err) => current && setAnswer({ products: null, error: mensajeError(err, 'No se pudieron leer los productos. Probá de nuevo.') }));
    return () => {
      current = false;
    };
  }, [query]);

  const { products, error } = answer;
  return (
    <div>
      <SearchInput value={text} onChange={setText} placeholder="Elegí el producto: nombre o EAN" />
      {error && <p role="alert" className={styles.error}>{error}</p>}
      {!products && !error && <p className={page.nota}>Cargando…</p>}
      {products?.length === 0 && (
        <p className={page.nota}>{query ? 'Ningún producto coincide.' : 'No hay unidades esperando su serie.'}</p>
      )}
      <ul className={styles.purchases}>
        {products?.map((product) => (
          <li key={product.item_id}>
            <span>
              <strong>{product.name}</strong>
              <small>EAN {product.code} · {units(product.missing, 'unidad', 'unidades')} sin serie</small>
            </span>
            <button type="button" className="btn-tesla outline-subtle-primary sm" aria-label={`Elegir ${product.name}`} onClick={() => onPick(product)}>
              Elegir
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
