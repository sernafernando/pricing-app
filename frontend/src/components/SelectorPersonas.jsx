import { useMemo, useState } from 'react';
import { SearchInput } from './shared/ProductFiltersPanel';
import marcas from './shared/ProductFiltersPanel.module.css';
import styles from './SelectorPersonas.module.css';

const normalizar = (texto) =>
  String(texto ?? '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase();

/**
 * THE people picker (frontend/AGENTS.md, "Choosing people"): the Marcas filter's pattern, a search box over a checkbox
 * list, so people are ticked one by one or narrowed by name first. Controlled: `seleccionados` is a Set of usuario_ids
 * and `onChange` gets the next Set. Teams are never a shortcut here: each person is chosen on purpose.
 *
 * `personas`: `[{usuario_id, nombre}]` (e.g. `/odoo/calendario/personas`). `titulo` names the list for screen readers
 * and heads it. `disabled` freezes it while its form loads or saves.
 */
export default function SelectorPersonas({ personas, seleccionados, onChange, titulo, disabled = false }) {
  const [busqueda, setBusqueda] = useState('');
  const visibles = useMemo(() => {
    const buscado = normalizar(busqueda.trim());
    return buscado ? personas.filter((p) => normalizar(p.nombre).includes(buscado)) : personas;
  }, [personas, busqueda]);

  const alternar = (usuarioId) => {
    const siguiente = new Set(seleccionados);
    if (siguiente.has(usuarioId)) siguiente.delete(usuarioId);
    else siguiente.add(usuarioId);
    onChange(siguiente);
  };

  return (
    <div className={styles.selector} role="group" aria-label={titulo}>
      <div className={marcas.dropdownHeaderRow}>
        <span className={styles.titulo}>{titulo}</span>
        {seleccionados.size > 0 && (
          <button type="button" className={marcas.clearButton} disabled={disabled} onClick={() => onChange(new Set())}>
            Limpiar ({seleccionados.size})
          </button>
        )}
      </div>
      <SearchInput placeholder="Buscar persona..." value={busqueda} onChange={setBusqueda} autoFocus={false} />
      <div className={`${marcas.content} ${styles.lista}`}>
        {visibles.map((p) => {
          const elegido = seleccionados.has(p.usuario_id);
          return (
            <label key={p.usuario_id} className={`${marcas.item} ${elegido ? marcas.itemSelected : ''}`}>
              <input type="checkbox" checked={elegido} disabled={disabled} onChange={() => alternar(p.usuario_id)} />
              <span>{p.nombre}</span>
            </label>
          );
        })}
        {visibles.length === 0 && (
          <span className={styles.vacio}>{personas.length === 0 ? 'No hay personas para elegir.' : 'Nadie coincide con la búsqueda.'}</span>
        )}
      </div>
    </div>
  );
}
