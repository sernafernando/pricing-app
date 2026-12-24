/**
 * CuponPagadoMLDetalle — the sales behind a "Cupón pagado por ML" row of the coupon campaigns table
 * (`GET /ml-ads/cupones/pagados-ml`), newest first and paginated. Owner 22/12: "cupón pagado por ml está en gauss y
 * está en tp, cómo hacemos para identificarlo llegado el caso?".
 *
 * It opens on the store of the clicked row; the switch goes to the other stores and to "Sin tienda", the sales whose
 * store could not be decided. `sinTienda`: a single store's view (the backend sends only its own), with no store text.
 */
import { useEffect, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import api from '../services/api';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import ModalTesla from '../components/ModalTesla';
import { SegmentedControl } from '../components/kit';
import { SIN_TIENDA, formatWhen, money } from './cuponesFormat';
import PhoneTable from '../components/kit/PhoneTable';
import shell from './AportesAdsML.module.css';
import styles from './CuponesAdsML.module.css';

const PAGE_SIZE = 50;
const INT = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const link = (mla) => `https://articulo.mercadolibre.com.ar/${mla.replace(/^(MLA)(\d+)$/, '$1-$2')}`;
// The switch's value of a store; the sales with no store take '' (no store has an empty name).
const keyOf = (tienda) => tienda ?? '';

export default function CuponPagadoMLDetalle({ desde, hasta, tienda, sinTienda = false, onClose }) {
  const [store, setStore] = useState(keyOf(tienda));
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    const filter = store === '' ? { sin_tienda: true } : { tienda: store };
    api
      .get('/ml-ads/cupones/pagados-ml', {
        params: { desde, hasta, page, page_size: PAGE_SIZE, ...(sinTienda ? {} : filter) },
      })
      .then((res) => {
        if (alive) setData(res.data);
      })
      .catch((err) => {
        if (!alive) return;
        setData(null);
        setError(apiErrorMessage(err, 'No se pudieron cargar las ventas con cupón pagado por ML'));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [desde, hasta, store, page, sinTienda]);

  const counted = new Map((data?.stores ?? []).map((s) => [keyOf(s.tienda), s.orders]));
  // "Sin tienda" is always offered, with 0 when every sale has its store.
  const options = [...new Set([...counted.keys(), store].filter((key) => key !== '')), ''].map((key) => ({
    value: key,
    label: `${key || SIN_TIENDA} (${INT.format(counted.get(key) ?? 0)})`,
  }));
  const sales = data?.sales ?? [];
  const total = data?.total ?? 0;
  const first = (page - 1) * PAGE_SIZE + 1;
  const columns = sinTienda ? 4 : 5;

  return (
    <ModalTesla
      isOpen
      onClose={onClose}
      title="Cupón pagado por ML"
      size="xl"
      footer={
        <div className={styles.detailFooter}>
          {total > 0 && (
            <span className={styles.pageInfo}>
              {`${INT.format(first)}–${INT.format(Math.min(page * PAGE_SIZE, total))} de ${INT.format(total)} ventas`}
            </span>
          )}
          <button
            type="button"
            className={styles.detailClose}
            disabled={loading || page === 1}
            onClick={() => setPage(page - 1)}
          >
            Anterior
          </button>
          <button
            type="button"
            className={styles.detailClose}
            disabled={loading || page * PAGE_SIZE >= total}
            onClick={() => setPage(page + 1)}
          >
            Siguiente
          </button>
          <button type="button" className={styles.detailClose} onClick={onClose}>
            Cerrar
          </button>
        </div>
      }
    >
      <div className={styles.paidBody}>
        {!sinTienda && data && (
          <div className={styles.paidStores}>
            <SegmentedControl
              label="Tienda"
              options={options}
              value={store}
              onChange={(next) => {
                setStore(next);
                setPage(1);
              }}
            />
          </div>
        )}
        {!sinTienda && store === '' && (
          <p className={shell.muted}>
            No se pudo saber la tienda de estas ventas: su publicación no figura con una tienda oficial conocida, o la
            venta tiene publicaciones de más de una tienda.
          </p>
        )}
        {error && (
          <div className={shell.alertError} role="alert">
            <AlertTriangle size={16} /> {error}
          </div>
        )}
        <PhoneTable className={shell.tableCard}>
          <table className={shell.table}>
            <thead>
              <tr>
                <th>Orden</th>
                <th>Fecha</th>
                <th>Publicación</th>
                {!sinTienda && <th>Tienda</th>}
                <th className={shell.num}>Ventas brutas</th>
              </tr>
            </thead>
            <tbody>
              {loading && (
                <tr>
                  <td colSpan={columns} className={shell.muted}>
                    Cargando…
                  </td>
                </tr>
              )}
              {!loading && !error && sales.length === 0 && (
                <tr>
                  <td colSpan={columns} className={shell.muted}>
                    No hay ventas con cupón pagado por ML.
                  </td>
                </tr>
              )}
              {!loading &&
                sales.map((s) => (
                  <tr key={s.order_id}>
                    <td>{s.order_id}</td>
                    <td className={styles.periodo}>{formatWhen(s.sold_at)}</td>
                    <td>
                      {s.items.map((item) => (
                        <div key={item.item_id} className={styles.paidItem}>
                          <a
                            className={styles.paidLink}
                            href={link(item.item_id)}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            {item.item_id}
                          </a>
                          {item.title && <span className={styles.paidTitle}>{item.title}</span>}
                        </div>
                      ))}
                    </td>
                    {!sinTienda && <td className={styles.periodo}>{s.tienda ?? SIN_TIENDA}</td>}
                    <td className={shell.num}>{money(s.gross)}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </PhoneTable>
      </div>
    </ModalTesla>
  );
}
