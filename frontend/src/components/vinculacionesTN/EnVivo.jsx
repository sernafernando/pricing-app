import { useState } from 'react';
import { Eye } from 'lucide-react';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';
import { formatEntero, formatPrecio, mensajeError } from './vinculacionesFormat';
import styles from './VinculacionesTN.module.css';

/** "Ver en Tienda Nube": the variant's price, promo and stock read live from TN on demand (or TN's error). */
export default function EnVivo({ tnVariantId }) {
  const [lectura, setLectura] = useState({ estado: 'inicial' });

  const leer = async () => {
    setLectura({ estado: 'cargando' });
    try {
      const { data } = await vinculacionesTNAPI.tnEnVivo(tnVariantId);
      setLectura({ estado: 'listo', data });
    } catch (err) {
      setLectura({ estado: 'error', mensaje: mensajeError(err, 'No se pudo leer Tienda Nube. Probá de nuevo en un rato.') });
    }
  };

  const { estado, data } = lectura;
  return (
    <span className={styles.apilado} data-testid={`en-vivo-${tnVariantId}`}>
      <button
        type="button"
        className="btn-tesla ghost sm"
        aria-label={`Ver en Tienda Nube la variante ${tnVariantId}`}
        onClick={leer}
        disabled={estado === 'cargando'}
      >
        <Eye size={14} aria-hidden="true" /> {estado === 'listo' ? 'Leer de nuevo' : 'Ver en Tienda Nube'}
      </button>
      {estado === 'cargando' && <span className={styles.secundario}>Leyendo…</span>}
      {estado === 'error' && <span className={styles.errorTexto}>{lectura.mensaje}</span>}
      {estado === 'listo' && (
        <>
          <span>Precio {formatPrecio(data.precio)}</span>
          <span className={styles.secundario}>
            {data.precio_promocional != null ? `Promo ${formatPrecio(data.precio_promocional)}` : 'Sin promo'}
          </span>
          <span className={styles.secundario}>
            {data.stock_ilimitado ? 'Stock ilimitado' : `Stock ${formatEntero(data.stock)}`}
          </span>
        </>
      )}
    </span>
  );
}
