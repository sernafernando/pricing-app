import styles from './EnvioClasicaBadge.module.css';
import { envioClasicaTitle } from './envioClasica';

/**
 * "Verificar costo de envío" next to a product's Clásica price when its Clásica publications have different shipping
 * costs (`envio_clasica_rango` of the listings): the markup prices one of them, a sale through another one does not
 * earn that markup. Without a range (equal costs or a single publication) it renders nothing.
 */
export default function EnvioClasicaBadge({ rango }) {
  if (!rango) return null;
  const title = envioClasicaTitle(rango);
  return (
    <span className={styles.badge} data-envio-clasica-rango title={title} aria-label={`Verificar costo de envío. ${title}`}>
      Verificar costo de envío
    </span>
  );
}
