import { useState } from 'react';
import { useDraggable } from '@dnd-kit/core';
import { GripVertical } from 'lucide-react';
import { fecha, nombre, pesos } from './formato';
import styles from './Oportunidades.module.css';

/**
 * One opportunity on the board. It is dragged by its handle only, so typing in the probability (Enter, Space) never
 * starts a keyboard drag. The probability is saved on Enter or when leaving the field; a value outside 0-100 goes back.
 */
export default function Tarjeta({ oportunidad: o, conVendedor, hoy, ocupado, onAbrir, onProbabilidad }) {
  const titulo = nombre(o);
  const { attributes, listeners, setNodeRef, transform, isDragging } = useDraggable({ id: `op-${o.id}`, disabled: ocupado });
  const [valor, setValor] = useState(String(o.probabilidad));
  const [anterior, setAnterior] = useState(o.probabilidad);
  if (anterior !== o.probabilidad) {
    // The server answered a new probability (a stage move or a save): show it.
    setAnterior(o.probabilidad);
    setValor(String(o.probabilidad));
  }

  const confirmar = async () => {
    const n = Number(valor);
    if (valor.trim() === '' || !Number.isInteger(n) || n < 0 || n > 100) {
      setValor(String(o.probabilidad));
      return;
    }
    // A refused save leaves the saved value as it was: show it again, not the refused one.
    if (n !== o.probabilidad && (await onProbabilidad(o, n)) === false) setValor(String(o.probabilidad));
  };
  const vencida = o.estado === 'abierta' && o.fecha_proxima_accion && o.fecha_proxima_accion < hoy;
  const desplazamiento = transform ? { transform: `translate(${transform.x}px, ${transform.y}px)` } : undefined;

  return (
    <article ref={setNodeRef} style={desplazamiento} className={isDragging ? `${styles.tarjeta} ${styles.arrastrando}` : styles.tarjeta} aria-label={titulo}>
      <div className={styles.tarjetaCabecera}>
        <button type="button" className={styles.asa} aria-label={`Mover ${titulo}`} {...attributes} {...listeners}>
          <GripVertical size={14} aria-hidden="true" />
        </button>
        <button type="button" className={styles.tarjetaTitulo} aria-label={`Abrir ${titulo}`} onClick={() => onAbrir(o)}>
          {titulo}
        </button>
      </div>
      {conVendedor && o.vendedor && <p className={styles.nota}>{o.vendedor}</p>}
      <p className={styles.nota}>{[o.segmento, o.categoria].filter(Boolean).join(' · ')}</p>
      <div className={styles.montos}>
        <span className={styles.monto}>{pesos(o.monto_estimado)}</span>
        <label className={styles.probabilidad}>
          <input
            type="number"
            min={0}
            max={100}
            step={1}
            className={styles.probabilidadCampo}
            aria-label={`Probabilidad de ${titulo}`}
            value={valor}
            disabled={ocupado}
            onChange={(e) => setValor(e.target.value)}
            onBlur={confirmar}
            onKeyDown={(e) => {
              if (e.key === 'Enter') e.currentTarget.blur();
              if (e.key === 'Escape') setValor(String(o.probabilidad));
            }}
          />
          %
        </label>
      </div>
      <p className={styles.nota}>Ponderado {pesos(o.monto_ponderado)}</p>
      {o.proxima_accion && (
        <p className={vencida ? `${styles.accion} ${styles.vencida}` : styles.accion}>
          {o.proxima_accion}
          {o.fecha_proxima_accion && ` · ${fecha(o.fecha_proxima_accion)}`}
          {vencida && ' (vencida)'}
        </p>
      )}
    </article>
  );
}
