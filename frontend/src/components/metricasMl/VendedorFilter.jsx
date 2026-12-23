import { useEffect, useRef, useState } from 'react';
import listStyles from '../shared/ProductFiltersPanel.module.css';
import { SearchInput } from '../shared/ProductFiltersPanel';
import styles from './VendedorFilter.module.css';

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

/**
 * The ventas por fuera salesperson filter, built on the Marca filter (`ProductFiltersPanel`; metricas-vendedor-scope
 * S1): one button with a badge of how many are chosen, opening the checklist of salespeople (`facets.vendedores`,
 * narrowed by the empresa chosen) with their documents (`counts`, `facets.vendedor_documentos`), the Marca search,
 * "Limpiar filtros (n)", and closing on Escape or a click outside. The same on Por fuera and Todo. `value` is the list
 * chosen (a plain name, from an old link, is a list of one; a full name stands for the board's 12-character cut);
 * `onChange` gets the new list ([] = all).
 */
export default function VendedorFilter({ options = [], counts, value = [], onChange }) {
  const [abierto, setAbierto] = useState(false);
  const [busqueda, setBusqueda] = useState('');
  const ref = useRef(null);
  const abiertoRef = useRef(abierto);
  abiertoRef.current = abierto;

  useEffect(() => {
    if (!abierto) return undefined;
    const fuera = (event) => {
      if (ref.current && !ref.current.contains(event.target)) setAbierto(false);
    };
    document.addEventListener('mousedown', fuera);
    return () => document.removeEventListener('mousedown', fuera);
  }, [abierto]);
  // Registered once, like the Marca filter's: preventDefault tells a host screen's own Escape handler to stand down.
  useEffect(() => {
    const escape = (event) => {
      if (event.key !== 'Escape' || !abiertoRef.current) return;
      event.preventDefault();
      setAbierto(false);
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, []);

  const elegidos = [
    ...new Set((Array.isArray(value) ? value : [value]).filter(Boolean).map((name) => comoOpcion(name, options))),
  ];
  const toggle = (name) => onChange(elegidos.includes(name) ? elegidos.filter((n) => n !== name) : [...elegidos, name]);
  // A salesperson chosen from a link that the period does not list stays in the list, ticked.
  const names = [...elegidos.filter((name) => !options.includes(name)), ...options];
  const buscada = busqueda.trim().toLowerCase();
  const visibles = buscada ? names.filter((name) => name.toLowerCase().includes(buscada)) : names;
  const resumen =
    elegidos.length === 0 ? 'Todos los vendedores' : elegidos.length === 1 ? elegidos[0] : `${elegidos.length} vendedores`;

  return (
    <div className={listStyles.panel} ref={ref}>
      <button
        type="button"
        className={`${listStyles.filterButton} ${elegidos.length ? listStyles.filterButtonActive : ''}`}
        data-filter="vendedores"
        aria-label={`Vendedor: ${resumen}`}
        aria-expanded={abierto}
        onClick={() => setAbierto((open) => !open)}
      >
        Vendedor
        {elegidos.length > 0 && <span className={listStyles.filterBadge}>{elegidos.length}</span>}
      </button>
      {abierto && (
        <div className={`${listStyles.dropdown} ${styles.dropdown}`}>
          <div className={listStyles.dropdownHeaderRow}>
            <h3>Vendedores</h3>
            {elegidos.length > 0 && (
              <button type="button" className={listStyles.clearButton} onClick={() => onChange([])}>
                Limpiar filtros ({elegidos.length})
              </button>
            )}
          </div>
          <SearchInput placeholder="Buscar vendedor..." value={busqueda} onChange={setBusqueda} />
          <div className={listStyles.content}>
            {visibles.map((name) => (
              <label key={name} className={`${listStyles.item} ${elegidos.includes(name) ? listStyles.itemSelected : ''}`}>
                <input type="checkbox" checked={elegidos.includes(name)} onChange={() => toggle(name)} />
                <span>{conCuenta(name, counts)}</span>
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
