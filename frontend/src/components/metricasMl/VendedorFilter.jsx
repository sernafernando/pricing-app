import { useEffect, useRef, useState } from 'react';
import chipStyles from '../kit/FacetChips.module.css';
import listStyles from '../shared/ProductFiltersPanel.module.css';
import styles from './VendedorFilter.module.css';

// How many salespeople get a chip of their own on Por fuera (approved mockup 2); the rest go in "Otro".
const TOP_CHIPS = 3;
const INT_FORMAT = new Intl.NumberFormat('es-AR');
// GBP prints the salesperson on documents cut to this many characters: the board lists those cut names, while an
// upload's "Ver métricas" link carries the report header's full name (backend LARGO_VENDEDOR_IMPRESO).
const LARGO_VENDEDOR_IMPRESO = 12;

/** The board's option a chosen name stands for: itself, or the option that is its cut to 12 characters. */
function comoOpcion(name, options) {
  if (options.includes(name) || name.length <= LARGO_VENDEDOR_IMPRESO) return name;
  const cortado = name.slice(0, LARGO_VENDEDOR_IMPRESO);
  return options.includes(cortado) ? cortado : name;
}

const conCuenta = (name, counts) => (counts?.[name] == null ? name : `${name} · ${INT_FORMAT.format(counts[name])}`);

/** "Vendedora Uno · 96" -- the " · " kept for the accessible name and hidden on screen, like FacetChips. */
function Name({ name, count }) {
  if (count === undefined || count === null) return name;
  return (
    <>
      <span>{name}</span> <span className={chipStyles.srOnly}>·</span>{' '}
      <span className={chipStyles.count}>{INT_FORMAT.format(count)}</span>
    </>
  );
}

/** The top salespeople by documents (ties and missing counts keep the board's order), the chosen ones always among
 * them. */
function topNames(options, counts, elegidos) {
  const ranked = counts
    ? options
        .map((name, index) => ({ name, index, n: counts[name] ?? 0 }))
        .sort((a, b) => b.n - a.n || a.index - b.index)
        .map(({ name }) => name)
    : options;
  const top = ranked.slice(0, TOP_CHIPS);
  for (const name of elegidos) if (!top.includes(name)) top.push(name);
  return top;
}

/** A button that opens a checklist of `names` with a search, like the Marca filter (`ProductFiltersPanel`). */
function Checklist({ label, ariaLabel, names, counts, elegidos, onToggle, onClear, compact, alignEnd = false }) {
  const [abierto, setAbierto] = useState(false);
  const [busqueda, setBusqueda] = useState('');
  const ref = useRef(null);
  useEffect(() => {
    if (!abierto) return undefined;
    const fuera = (event) => {
      if (ref.current && !ref.current.contains(event.target)) setAbierto(false);
    };
    const escape = (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      setAbierto(false);
    };
    document.addEventListener('mousedown', fuera);
    window.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('mousedown', fuera);
      window.removeEventListener('keydown', escape);
    };
  }, [abierto]);
  const marcados = names.filter((name) => elegidos.includes(name));
  const buscada = busqueda.trim().toLowerCase();
  const visibles = buscada ? names.filter((name) => name.toLowerCase().includes(buscada)) : names;
  return (
    <div className={listStyles.panel} ref={ref}>
      <button
        type="button"
        className={`${listStyles.filterButton} ${compact ? listStyles.compact : ''} ${marcados.length ? listStyles.filterButtonActive : ''}`}
        aria-label={ariaLabel}
        aria-expanded={abierto}
        onClick={() => setAbierto((open) => !open)}
      >
        {label}
        {compact && marcados.length > 0 && <span className={listStyles.filterBadge}>{marcados.length}</span>}
      </button>
      {abierto && (
        <div className={`${listStyles.dropdown} ${styles.dropdown} ${alignEnd ? styles.alignEnd : ''}`}>
          <div className={listStyles.dropdownHeaderRow}>
            <h3>Vendedores</h3>
            {elegidos.length > 0 && (
              <button type="button" className={listStyles.clearButton} onClick={onClear}>
                Limpiar ({elegidos.length})
              </button>
            )}
          </div>
          <div className={listStyles.searchWrap} data-filter-search>
            <input
              type="text"
              placeholder="Buscar vendedor..."
              value={busqueda}
              onChange={(event) => setBusqueda(event.target.value)}
              // Opening the list is asking to search it, like the Marca filter.
              autoFocus
            />
          </div>
          <div className={listStyles.content}>
            {visibles.map((name) => (
              <label key={name} className={`${listStyles.item} ${elegidos.includes(name) ? listStyles.itemSelected : ''}`}>
                <input type="checkbox" checked={elegidos.includes(name)} onChange={() => onToggle(name)} />
                <span>{conCuenta(name, counts)}</span>
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * The ventas por fuera salesperson filter (vpf-metricas-canal-fe, approved mockups 1 and 2; several at once,
 * vpf-vendedores-multi L1): all salespeople or any set of them (`facets.vendedores`, narrowed by the empresa chosen).
 * `chips` (Por fuera) shows "Todos" and the salespeople with most documents (`counts`, `facets.vendedor_documentos`) as
 * chips with their counts, each adding or removing its salesperson, the rest in "Otro" (a checklist); `select` (Todo)
 * is one button with the checklist. `value` is the list chosen (a plain name, from an old link, is a list of one);
 * `onChange` gets the new list ([] = Todos). A full name a link carries stands for the board's cut option.
 */
export default function VendedorFilter({ options = [], counts, value = [], onChange, variant = 'select' }) {
  const elegidos = [...new Set((Array.isArray(value) ? value : [value]).filter(Boolean).map((name) => comoOpcion(name, options)))];
  const toggle = (name) => onChange(elegidos.includes(name) ? elegidos.filter((n) => n !== name) : [...elegidos, name]);
  const clear = () => onChange([]);
  if (variant === 'chips') {
    const top = topNames(options, counts, elegidos);
    const others = options.filter((name) => !top.includes(name));
    return (
      <div className={chipStyles.row} role="group" aria-label="Vendedores">
        <button
          type="button"
          className={`${chipStyles.chip} ${elegidos.length === 0 ? chipStyles.chipActive : ''}`}
          aria-pressed={elegidos.length === 0}
          onClick={clear}
        >
          Todos
        </button>
        {top.map((name) => (
          <button
            key={name}
            type="button"
            className={`${chipStyles.chip} ${elegidos.includes(name) ? chipStyles.chipActive : ''}`}
            aria-pressed={elegidos.includes(name)}
            onClick={() => toggle(name)}
          >
            <Name name={name} count={counts?.[name]} />
          </button>
        ))}
        {others.length > 0 && (
          <Checklist
            label="Otro"
            ariaLabel="Otro"
            alignEnd
            names={others}
            counts={counts}
            elegidos={elegidos}
            onToggle={toggle}
            onClear={clear}
            compact
          />
        )}
      </div>
    );
  }
  // A salesperson chosen from a link that the period does not list stays in the list, ticked.
  const names = [...elegidos.filter((name) => !options.includes(name)), ...options];
  const resumen =
    elegidos.length === 0 ? 'Todos los vendedores' : elegidos.length === 1 ? elegidos[0] : `${elegidos.length} vendedores`;
  return (
    <Checklist
      label={resumen}
      ariaLabel={`Vendedor: ${resumen}`}
      names={names}
      counts={counts}
      elegidos={elegidos}
      onToggle={toggle}
      onClear={clear}
    />
  );
}
