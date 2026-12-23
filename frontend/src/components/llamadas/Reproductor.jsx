import { useEffect, useRef, useState } from 'react';
import { Pause, Play } from 'lucide-react';
import api from '../../services/api';
import { duracion, fechaHora } from './formato';
import styles from './Llamadas.module.css';

const VELOCIDADES = [1, 1.25, 1.5, 2];

/**
 * The recording open in a row: play, pause, seek and speed. The audio comes through Pricing as a blob (the request
 * carries the session; Anura's address never reaches the browser) and is freed when the row closes. The page keeps
 * one open at a time, so opening another stops this one; `onSonar` tells it whether this one is sounding.
 */
export default function Reproductor({ llamada, onSonar }) {
  const audio = useRef(null);
  const [src, setSrc] = useState(null);
  const [error, setError] = useState(false);
  const [sonando, setSonando] = useState(false);
  const [intento, setIntento] = useState(0);
  const [posicion, setPosicion] = useState(0);
  const [total, setTotal] = useState(llamada.hablado_seg);
  const [velocidad, setVelocidad] = useState(1);
  const id = llamada.anura_id;

  useEffect(() => {
    const pedido = new AbortController();
    let url = null;
    api
      .get(`/crm/llamadas/${id}/grabacion`, { responseType: 'blob', signal: pedido.signal })
      .then(({ data }) => {
        if (pedido.signal.aborted) return;
        url = window.URL.createObjectURL(data);
        setSrc(url);
      })
      .catch(() => !pedido.signal.aborted && setError(true));
    return () => {
      pedido.abort();
      if (url) window.URL.revokeObjectURL(url);
    };
  }, [id, intento]);

  useEffect(() => {
    onSonar(sonando);
    return () => onSonar(false);
  }, [sonando, onSonar]);

  const fallar = () => {
    setSonando(false);
    setError(true);
  };
  const reintentar = () => {
    setSrc(null);
    setError(false);
    setIntento((n) => n + 1);
  };
  if (error) {
    return (
      <div className={styles.reproductor}>
        <span role="alert" className={styles.sinAudio}>
          No se pudo reproducir
        </span>
        <button type="button" className={styles.vincular} onClick={reintentar}>
          Reintentar
        </button>
      </div>
    );
  }
  if (!src) return <span className={styles.sinAudio}>Cargando…</span>;

  const alternar = () => {
    if (sonando) audio.current.pause();
    else audio.current.play()?.catch(fallar);
  };
  const cambiarVelocidad = (e) => {
    const nueva = Number(e.target.value);
    setVelocidad(nueva);
    audio.current.playbackRate = nueva;
  };
  return (
    <div className={styles.reproductor} role="group" aria-label={`Grabación del ${fechaHora(llamada.fecha)}`}>
      <audio
        ref={audio}
        src={src}
        autoPlay
        onPlay={() => setSonando(true)}
        onPause={() => setSonando(false)}
        onEnded={() => setSonando(false)}
        onError={fallar}
        onTimeUpdate={(e) => setPosicion(e.currentTarget.currentTime)}
        onLoadedMetadata={(e) => Number.isFinite(e.currentTarget.duration) && setTotal(e.currentTarget.duration)}
      />
      <button
        type="button"
        className={styles.boton}
        aria-label={sonando ? 'Pausar' : 'Reproducir'}
        title={sonando ? 'Pausar' : 'Reproducir'}
        onClick={alternar}
      >
        {sonando ? <Pause size={14} aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}
      </button>
      <input
        type="range"
        className={styles.barra}
        aria-label="Posición"
        aria-valuetext={`${duracion(posicion)} de ${duracion(total)}`}
        min={0}
        max={Math.max(1, Math.floor(total))}
        step={1}
        value={Math.min(Math.floor(posicion), Math.max(1, Math.floor(total)))}
        onChange={(e) => {
          audio.current.currentTime = Number(e.target.value);
          setPosicion(Number(e.target.value));
        }}
      />
      <span className={styles.tiempo}>{`${duracion(posicion)} / ${duracion(total)}`}</span>
      <select className={styles.velocidad} aria-label="Velocidad" value={velocidad} onChange={cambiarVelocidad}>
        {VELOCIDADES.map((v) => (
          <option key={v} value={v}>{`${String(v).replace('.', ',')}x`}</option>
        ))}
      </select>
    </div>
  );
}
