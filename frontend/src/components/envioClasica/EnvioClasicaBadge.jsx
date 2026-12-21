import styles from './EnvioClasicaBadge.module.css';

const pesos = (monto) => `$${Number(monto).toLocaleString('es-AR', { maximumFractionDigits: 0 })}`;

/**
 * Tooltip of the badge: the range of the Clásica publications' shipping costs and the one the markup uses (the
 * product's cost: its PM choice, else the dearest of ALL its active publications).
 */
export function envioClasicaTitle({ minimo, maximo, usado }) {
  const usa = Math.round(usado) === Math.round(maximo) ? `el más alto (${pesos(maximo)})` : pesos(usado);
  return `Envíos entre ${pesos(minimo)} y ${pesos(maximo)} en sus publicaciones Clásica; el markup usa ${usa}.`;
}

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
