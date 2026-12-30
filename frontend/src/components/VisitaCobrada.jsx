import styles from './TabEnviosFlex.module.css';

const fechaHora = (valor) => {
  const fecha = new Date(valor);
  if (Number.isNaN(fecha.getTime())) return '';
  return ` el ${fecha.toLocaleString('es-AR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })}`;
};

/** Who says it: a person when somebody decided, MercadoLibre if not. */
const origen = (envio) => {
  if (envio.visita_cobrada_at) {
    return `Lo decidió ${envio.visita_cobrada_usuario_nombre || 'una persona'}${fechaHora(envio.visita_cobrada_at)}`;
  }
  if (envio.visita_ml_at) return `Según MercadoLibre, fueron${fechaHora(envio.visita_ml_at)}`;
  return 'Según MercadoLibre, no fueron hasta la casa';
};

/** The tick of a cancelled Flex sale that was not delivered: ticked, our logistics charges the trip. */
export default function VisitaCobrada({ envio, guardando, onCambiar }) {
  return (
    <label className={styles.visitaCobrada} title={origen(envio)} onClick={(ev) => ev.stopPropagation()}>
      <input
        type="checkbox"
        checked={!!envio.visita_cobrada}
        disabled={guardando}
        onChange={(ev) => onCambiar(ev.target.checked)}
      />
      <span>Fueron hasta la casa del cliente: la logística lo cobra igual</span>
    </label>
  );
}
