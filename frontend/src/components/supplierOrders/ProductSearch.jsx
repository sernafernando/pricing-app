import { useEffect, useState } from 'react';
import api from '../../services/api';
import { useDebounce } from '../../hooks/useDebounce';
import SearchInput from '../SearchInput';
import styles from './ProductSearch.module.css';
import { URL } from './orderFields';

const MIN_CHARS = 2;

/** Finds a product by name, code or EAN, and hands it to `onAdd`. */
export default function ProductSearch({ onAdd }) {
  const [text, setText] = useState('');
  const [found, setFound] = useState({ q: '', items: [], failed: false });
  const [tries, setTries] = useState(0);
  const q = useDebounce(text.trim(), 300);

  useEffect(() => {
    if (q.length < MIN_CHARS) return undefined;
    let live = true;
    api
      .get(`${URL}/productos`, { params: { q } })
      .then(({ data }) => live && setFound({ q, items: data, failed: false }))
      .catch(() => live && setFound({ q, items: [], failed: true }));
    return () => {
      live = false;
    };
  }, [q, tries]);

  // An answer is shown only for what is written now.
  const open = found.q !== '' && found.q === text.trim();
  return (
    <div className={styles.wrapper}>
      <SearchInput
        value={text}
        onChange={setText}
        placeholder="Agregar producto (nombre o EAN)…"
        size="sm"
        inputProps={{ 'aria-label': 'Agregar producto' }}
        onKeyDown={(e) => e.key === 'Enter' && e.preventDefault()}
      />
      {open && found.items.length === 0 && (
        <p className={styles.empty} role="status">
          {found.failed ? 'No se pudo buscar. ' : 'Sin resultados'}
          {found.failed && <button type="button" className={styles.again} onClick={() => setTries((n) => n + 1)}>Reintentar</button>}
        </p>
      )}
      {open && found.items.length > 0 && (
        <ul className={styles.list}>
          {found.items.map((product) => (
            <li key={product.item_id}>
              <button
                type="button"
                className={styles.option}
                onClick={() => {
                  onAdd(product);
                  setText('');
                }}
              >
                {product.name} <span className={styles.code}>#{product.code}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
