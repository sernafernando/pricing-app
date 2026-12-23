import styles from './FacetChips.module.css';

const INT_FORMAT = new Intl.NumberFormat('es-AR');

/**
 * FacetChips — ventas-ml-rediseno PR14.T7/T8 (LISTING R30, design D13).
 *
 * A pure renderer for one filter axis's live facet counts. This component
 * NEVER recomputes a count: `total` and every `counts[value]` come from
 * the backend's own `facets` response for the CURRENT combined filter set
 * (the other axis, search, date range...) — the consistency bug this
 * component must not reintroduce was counting client-side once already.
 *
 * Looks like the Stitch `listado` chips: label + count, the active one
 * filled with the primary colour. The " · " between them is kept in the
 * DOM (visually hidden) so the accessible name still reads "Pagada · 3".
 */
function ChipContent({ label, count, tone, counted }) {
  return (
    <>
      {tone && <span className={styles.dot} data-tone={tone} aria-hidden="true" />}
      {/* The spaces are separate text nodes on purpose: the accessible name
          keeps them ("Pagada · 3"), the flex layout drops them. */}
      <span>{label}</span>
      {counted && (
        <>
          {' '}
          <span className={styles.srOnly}>·</span> <span className={styles.count}>{INT_FORMAT.format(count ?? 0)}</span>
        </>
      )}
    </>
  );
}

/**
 * Without `counts` and without `total` (both null) the chips carry no count at all: an axis nobody counted is never a
 * false 0. With either one every chip reads its count, 0 where it has none.
 * `hints` (optional, per option value): a tooltip for that chip, e.g. why it can read 0 and still select rows.
 * `allLabel` (optional): the name of the chip that clears the axis, "Todas" unless the axis is masculine ("Todos").
 * `allLast` (optional): put that chip after the options instead of before them.
 * `tones` (optional, per option value): a small dot before the label, `success`, `warning`, `neutral` or `danger`.
 */
export default function FacetChips({
  label,
  options,
  labels,
  counts,
  hints,
  total,
  activeValue,
  onChange,
  allLabel = 'Todas',
  allLast = false,
  tones,
}) {
  const counted = counts != null || total != null;
  const allChip = (
    <button
      type="button"
      className={`${styles.chip} ${activeValue === '' ? styles.chipActive : ''}`}
      aria-pressed={activeValue === ''}
      onClick={() => onChange('')}
    >
      <ChipContent label={allLabel} count={total} counted={counted} />
    </button>
  );
  return (
    <div className={styles.row} role="group" aria-label={label}>
      {!allLast && allChip}
      {options.map((value) => (
        <button
          key={value}
          type="button"
          className={`${styles.chip} ${activeValue === value ? styles.chipActive : ''}`}
          aria-pressed={activeValue === value}
          title={hints?.[value]}
          onClick={() => onChange(activeValue === value ? '' : value)}
        >
          <ChipContent label={labels[value] ?? value} count={counts?.[value]} tone={tones?.[value]} counted={counted} />
        </button>
      ))}
      {allLast && allChip}
    </div>
  );
}
