import { Lock } from 'lucide-react';
import { SwitchChip } from '../kit';
import { FAMILIAS_NOTIFICACION } from '../../utils/notificacionFamilias';
import styles from './SuscripcionesNotificaciones.module.css';

const ETIQUETA_FAMILIA = Object.fromEntries(
  FAMILIAS_NOTIFICACION.filter((f) => f.key).map((f) => [f.key, f.label]),
);

// Own list speaks to the user ("tu"); another user's list (admin screen) speaks about him ("su").
const TEXTOS = {
  propio: {
    cuandoToca: 'Solo cuando te toca (por ejemplo, el pedido a tu cargo)',
    porRol: 'Por tu rol o permisos',
    sinRol: 'Tu rol no la recibe',
  },
  otro: {
    cuandoToca: 'Solo cuando le toca (por ejemplo, el pedido a su cargo)',
    porRol: 'Por su rol o permisos',
    sinRol: 'Su rol no la recibe',
  },
};

function detalle(tipo, textos) {
  if (tipo.por_defecto === null) return textos.cuandoToca;
  if (tipo.override === null) return tipo.por_defecto ? textos.porRol : textos.sinRol;
  return tipo.override ? 'Activada a mano' : 'Silenciada a mano';
}

/**
 * The notification tipos a user receives, grouped by family, one switch per tipo.
 * Presentational: `onCambiar(tipo, recibir)` asks for a change; `puedeEditar` false shows it read-only;
 * `propio` false words the reasons for another user (admin screen).
 */
export default function ListaSuscripciones({ tipos, puedeEditar, guardando, onCambiar, avisoSoloLectura, propio = true }) {
  const textos = propio ? TEXTOS.propio : TEXTOS.otro;
  const familias = [...new Set(tipos.map((t) => t.familia))];
  return (
    <div className={styles.lista}>
      {!puedeEditar && (
        <p className={styles.soloLectura}>
          <Lock size={14} aria-hidden="true" /> {avisoSoloLectura}
        </p>
      )}
      {familias.map((familia) => (
        <section key={familia} className={styles.familia} aria-label={ETIQUETA_FAMILIA[familia] || familia}>
          <h3 className={styles.familiaTitulo}>{ETIQUETA_FAMILIA[familia] || familia}</h3>
          <ul className={styles.tipos}>
            {tipos
              .filter((t) => t.familia === familia)
              .map((t) => (
                <li key={t.tipo} className={styles.tipo}>
                  <div className={styles.tipoTexto}>
                    <span className={styles.tipoLabel}>{t.label}</span>
                    <span className={styles.tipoDetalle}>{detalle(t, textos)}</span>
                  </div>
                  <SwitchChip
                    label={t.recibe === false ? 'No recibe' : 'Recibe'}
                    checked={t.recibe !== false}
                    disabled={!puedeEditar || guardando === t.tipo}
                    title={t.tipo}
                    className={styles.chip}
                    onChange={(recibir) => onCambiar(t.tipo, recibir)}
                  />
                </li>
              ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
