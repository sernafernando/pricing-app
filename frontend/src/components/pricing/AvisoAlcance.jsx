import { formatAmount } from '../../utils/ventasMlFormat';
import { Empty, MarkupChip } from './PriceParts';
import { isBlank } from './priceFormat';
import styles from './SobreCosto.module.css';

const avisos = (n) => `${n} aviso${n === 1 ? '' : 's'}`;
const unir = (partes) => (partes.length < 2 ? partes.join('') : `${partes.slice(0, -1).join(', ')} y ${partes.at(-1)}`);

/** "2 avisos de Gauss y 1 aviso sin tienda": the publications a save moves outside the TP store. */
const textoOtrasTiendas = (tiendas) =>
  unir(tiendas.filter((t) => !t.es_tp).map((t) => (t.store_id === null ? `${avisos(t.avisos)} sin tienda` : `${avisos(t.avisos)} de ${t.nombre}`)));

/**
 * What saving a price over the Costo TP moves: the price is the product's, so every store with publications on the
 * lists it rewrites is there, with the markup of the price being set today and after -- the TP store's over the
 * Costo TP, the others' over the costo SI.
 *
 * @param {object} props
 * @param {object} props.alcance `GET /precios/alcance`.
 * @param {{ tp: object, si: object }} props.markups `{ hoy, despues }` over each cost.
 * @param {number|null} props.antes The price saved now.
 * @param {boolean} [props.borra] The price is being cleared, with its cuotas.
 */
export default function AvisoAlcance({ alcance, markups, antes, borra = false }) {
  const otras = textoOtrasTiendas(alcance.tiendas);
  return (
    <div className={styles.alcance}>
      <p className={styles.linea}>
        El precio es del producto{isBlank(antes) ? '' : ` (hoy $ ${formatAmount(antes)})`}: cambia en todas las tiendas que lo comparten.
      </p>
      {alcance.tiendas.length > 0 && (
        <table className={styles.tabla}>
          <thead>
            <tr>
              <th scope="col">Tienda</th>
              <th scope="col">Avisos</th>
              <th scope="col">Markup hoy</th>
              <th scope="col">Después</th>
            </tr>
          </thead>
          <tbody>
            {alcance.tiendas.map((tienda) => {
              const { hoy, despues } = tienda.es_tp ? markups.tp : markups.si;
              return (
                <tr key={tienda.store_id ?? 'sin-tienda'}>
                  <th scope="row">
                    {tienda.nombre} <span className={styles.sobre}>s/ {tienda.es_tp ? 'Costo TP' : 'Costo SI'}</span>
                  </th>
                  <td>{tienda.avisos}</td>
                  <td>{isBlank(hoy) ? <Empty /> : <MarkupChip value={hoy} />}</td>
                  <td>{isBlank(despues) ? <Empty /> : <MarkupChip value={despues} />}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {alcance.listas.length > 1 && <p className={styles.linea}>{borra ? 'También se borran' : 'También se recalculan'} los precios de 3, 6, 9 y 12 cuotas: los avisos de esas listas están contados.</p>}
      {otras && (
        <p className={styles.linea}>
          <strong>También cambia el precio de lista de {otras}.</strong>
        </p>
      )}
      {alcance.sin_lista > 0 && (
        <p className={styles.linea}>
          De {alcance.sin_lista === 1 ? 'uno de esos avisos' : `${alcance.sin_lista} de esos avisos`} no se sabe con seguridad la lista: puede que también cambie{alcance.sin_lista === 1 ? '' : 'n'}.
        </p>
      )}
      {alcance.web_transferencia && (
        <p className={styles.linea}>También cambia el precio de Web Transferencia, y con él el de Tienda Nube si el producto está publicado ahí.</p>
      )}
    </div>
  );
}
