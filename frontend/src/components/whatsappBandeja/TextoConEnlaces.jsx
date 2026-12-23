import { Fragment, useEffect, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { partes } from './formato';
import styles from './WhatsappBandeja.module.css';

function Copiar({ url }) {
  const [copiado, setCopiado] = useState(false);
  useEffect(() => {
    if (!copiado) return undefined;
    const t = setTimeout(() => setCopiado(false), 2000);
    return () => clearTimeout(t);
  }, [copiado]);
  const copiar = async () => {
    try {
      await navigator.clipboard.writeText(url);
      setCopiado(true);
    } catch {
      setCopiado(false);
    }
  };
  return (
    <button type="button" className={styles.copiar} aria-label={copiado ? 'Enlace copiado' : `Copiar enlace ${url}`} title="Copiar enlace" onClick={copiar}>
      {copiado ? <Check size={12} aria-hidden="true" /> : <Copy size={12} aria-hidden="true" />}
    </button>
  );
}

/**
 * A message's text with its http(s) links clickable (they open in a new tab, without handing this page to the other
 * site) and a copy button next to each (WAHA bandeja B3b, owner L-owner-0412-1).
 */
export default function TextoConEnlaces({ texto }) {
  return partes(texto).map((p, i) =>
    p.url ? (
      <span key={i} className={styles.enlace}>
        <a href={p.url} target="_blank" rel="noopener noreferrer">
          {p.url}
        </a>
        <Copiar url={p.url} />
      </span>
    ) : (
      <Fragment key={i}>{p.texto}</Fragment>
    ),
  );
}
