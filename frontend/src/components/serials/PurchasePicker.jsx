import { useEffect, useState } from 'react';
import { useDebounce } from '../../hooks/useDebounce';
import page from '../../pages/VentaFueraPedidos.module.css';
import api from '../../services/api';
import SearchInput from '../SearchInput';
import { mensajeError } from '../ventasFueraPdf/formato';
import { dayOf, purchaseState, units } from './format';
import styles from './Serials.module.css';

/** The purchases with units without serial, the last to arrive first. Searching also finds the finished ones. */
export default function PurchasePicker({ onPick }) {
  const [text, setText] = useState('');
  const [answer, setAnswer] = useState({ data: null, error: null });
  const query = useDebounce(text, 300).trim();

  useEffect(() => {
    let current = true;
    api
      .get('/serial-units/purchases', { params: query ? { q: query } : {} })
      .then(({ data }) => current && setAnswer({ data, error: null }))
      .catch((err) => current && setAnswer({ data: null, error: mensajeError(err, 'No se pudieron leer las compras. Probá de nuevo.') }));
    return () => {
      current = false;
    };
  }, [query]);

  const { data, error } = answer;
  if (data && !data.enabled) {
    return <section className={page.tarjeta}><p className={page.nota}>La carga de series todavía no está encendida.</p></section>;
  }
  return (
    <section className={page.tarjeta}>
      <h2>Compras con unidades sin serie</h2>
      <SearchInput value={text} onChange={setText} placeholder="Número de compra o proveedor" />
      <p className={page.nota}>Las que ya tienen todas sus series también se encuentran buscándolas.</p>
      {error && <p role="alert" className={styles.error}>{error}</p>}
      {!data && !error && <p className={page.nota}>Cargando…</p>}
      {data?.purchases.length === 0 && (
        <p className={page.nota}>{query ? 'Ninguna compra coincide. Las que no tienen orden en GBP no se pueden seriar.' : 'No hay unidades esperando su serie.'}</p>
      )}
      <ul className={styles.purchases}>
        {data?.purchases.map((purchase) => (
          <li key={purchase.id}>
            <span>
              <strong>Compra N° {purchase.number}, {purchase.supplier}</strong>
              <small>
                Llegó el {dayOf(purchase.arrived_on)} · {units(purchase.products, 'producto lleva', 'productos llevan')} serie ·{' '}
                {purchaseState(purchase)}
              </small>
            </span>
            <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => onPick(purchase.id)}>
              {purchase.missing > 0 ? `Seriar ${purchase.missing}` : 'Ver series'}
            </button>
          </li>
        ))}
      </ul>
      {data?.more && <p className={page.nota}>Se ven las {data.purchases.length} últimas que llegaron. Las demás, buscalas por número o proveedor.</p>}
    </section>
  );
}
