import { useEffect, useState } from 'react';
import { vinculacionesTNAPI } from '../../services/vinculacionesTNAPI';
import { TIPO_ACCION, cambiosDe, formatFecha, mensajeError } from './vinculacionesFormat';
import styles from './VinculacionesTN.module.css';

/** One variant's corrections, pilot changes and pushes from the audit, newest first. */
export default function Historial({ tnVariantId }) {
  const [lectura, setLectura] = useState({ estado: 'cargando', filas: [] });

  useEffect(() => {
    let activo = true;
    vinculacionesTNAPI
      .historial(tnVariantId)
      .then(({ data }) => activo && setLectura({ estado: 'listo', filas: data ?? [] }))
      .catch((err) => activo && setLectura({ estado: 'error', filas: [], mensaje: mensajeError(err, 'No se pudo cargar el historial.') }));
    return () => {
      activo = false;
    };
  }, [tnVariantId]);

  if (lectura.estado === 'cargando') return <p className={styles.nota}>Cargando historial…</p>;
  if (lectura.estado === 'error') return <p className={styles.errorTexto}>{lectura.mensaje}</p>;
  if (lectura.filas.length === 0) return <p className={styles.nota}>Sin cambios registrados.</p>;

  return (
    <ol className={styles.historial} aria-label={`Historial de la variante ${tnVariantId}`}>
      {lectura.filas.map((entrada) => {
        const cambios = cambiosDe(entrada);
        return (
          <li key={entrada.id} className={styles.historialEntrada}>
            <span className={styles.historialCabecera}>
              {formatFecha(entrada.fecha)} · {TIPO_ACCION[entrada.tipo_accion] ?? entrada.tipo_accion} ·{' '}
              {entrada.usuario ?? 'Sistema'}
            </span>
            {cambios.length > 0 && <span className={styles.secundario}>{cambios.join(' · ')}</span>}
            {entrada.comentario && <span className={styles.secundario}>Motivo: {entrada.comentario}</span>}
          </li>
        );
      })}
    </ol>
  );
}
