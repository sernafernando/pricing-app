import { clasicaOriginTitle } from './clasicaAutoDelete';
import styles from './ClasicaOriginBadge.module.css';

const KINDS = {
  average: { text: 'Prom.', label: 'Markup promedio', className: 'average' },
  safety: { text: 'Seg.', label: 'Markup de seguridad', className: 'safety' },
};

// Marks a Clásica price that the automatic deletion rule set at a markup: "Prom." (average of the last operations)
// or "Seg." (safety markup). A normal price (no origin) renders nothing. `origin` is the row's `clasica_origin`.
export default function ClasicaOriginBadge({ origin }) {
  const kind = origin && KINDS[origin.kind];
  if (!kind) return null;
  const title = clasicaOriginTitle(origin);
  return (
    <span
      className={`${styles.badge} ${styles[kind.className]}`}
      data-clasica-origin={origin.kind}
      title={title}
      aria-label={`${kind.label}. ${title}`}
    >
      {kind.text}
    </span>
  );
}
