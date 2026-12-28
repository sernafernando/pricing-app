import { useRef, useState } from 'react';
import { mover } from './esquinas';
import s from './FichaImagenes.module.css';

const NOMBRES = ['arriba a la izquierda', 'arriba a la derecha', 'abajo a la derecha', 'abajo a la izquierda'];
const FLECHAS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

/**
 * The photo with its screen's four corners on top. Each corner is dragged, or moved with the arrows (Shift: 10 at a
 * time). Coordinates are pixels of the photo, whatever size it is shown at.
 *
 * @param {object} props
 * @param {string} props.src
 * @param {number} props.ancho
 * @param {number} props.alto
 * @param {[number, number][]} props.esquinas Top left, top right, bottom right, bottom left.
 * @param {((esquinas: [number, number][]) => void) | null} props.onEsquinas Null: the corners are only shown.
 */
export default function MarcarPantalla({ src, ancho, alto, esquinas, onEsquinas }) {
  const svg = useRef(null);
  const [arrastrando, setArrastrando] = useState(null);

  const llevar = (indice, evento) => {
    const marco = svg.current.getBoundingClientRect();
    const punto = [((evento.clientX - marco.left) * ancho) / marco.width, ((evento.clientY - marco.top) * alto) / marco.height];
    onEsquinas(mover(esquinas, indice, punto, { ancho, alto }));
  };
  const conTeclado = (indice, evento) => {
    const paso = FLECHAS[evento.key];
    if (!paso) return;
    evento.preventDefault();
    const cuanto = evento.shiftKey ? 10 : 1;
    const [x, y] = esquinas[indice];
    onEsquinas(mover(esquinas, indice, [x + paso[0] * cuanto, y + paso[1] * cuanto], { ancho, alto }));
  };

  return (
    <div className={s.marco}>
      <img src={src} alt="Foto de la base" draggable={false} />
      <svg ref={svg} viewBox={`0 0 ${ancho} ${alto}`} className={s.puntos}>
        <polygon points={esquinas.map((p) => p.join(',')).join(' ')} className={s.contorno} />
        {onEsquinas &&
          esquinas.map(([x, y], i) => (
            <g
              key={NOMBRES[i]}
              role="button"
              tabIndex={0}
              aria-label={`Esquina de ${NOMBRES[i]}`}
              className={arrastrando === i ? `${s.punto} ${s.puntoActivo}` : s.punto}
              onPointerDown={(e) => {
                if (e.button !== 0) return;
                e.currentTarget.setPointerCapture?.(e.pointerId);
                setArrastrando(i);
              }}
              onPointerMove={(e) => arrastrando === i && llevar(i, e)}
              onPointerUp={() => setArrastrando(null)}
              onPointerCancel={() => setArrastrando(null)}
              onKeyDown={(e) => conTeclado(i, e)}
            >
              <circle cx={x} cy={y} r={ancho * 0.05} className={s.puntoZona} />
              <circle cx={x} cy={y} r={ancho * 0.014} className={s.puntoMarca} />
            </g>
          ))}
      </svg>
    </div>
  );
}
