import { useEffect, useId, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Search } from 'lucide-react';
import { buscarEnMenu } from '../utils/buscarMenu';
import styles from './MenuBuscador.module.css';

/**
 * Menu search box (owner: "hay que hacer un buscador para el menú porque ya está complicado encontrar todo"). It
 * searches only `secciones` as given: the caller passes the entries the user may see (permissions and personal menu
 * already applied). Enter opens the selected result (the first by default), arrows move, Esc clears the text and,
 * with the box already empty, calls `onCerrar` (the palette closes).
 */
export default function MenuBuscador({ secciones, claves, onIr, onCerrar, onBuscando, autoFocus = false, inputRef }) {
  const [texto, setTexto] = useState('');
  const [activo, setActivo] = useState(0);
  const navigate = useNavigate();
  const listaId = useId();
  const resultados = buscarEnMenu(secciones, texto, claves);
  const buscando = texto.trim() !== '';

  // When the box goes away (the sidebar folds, the edit mode starts, the mobile menu closes) its text goes with it:
  // the caller must not stay in "searching" and keep the sections hidden.
  const onBuscandoRef = useRef(onBuscando);
  onBuscandoRef.current = onBuscando;
  useEffect(() => () => onBuscandoRef.current?.(false), []);

  const cambiar = (valor) => {
    setTexto(valor);
    setActivo(0);
    onBuscando?.(valor.trim() !== '');
  };

  const ir = (resultado) => {
    if (!resultado) return;
    navigate(resultado.item.path);
    cambiar('');
    onIr?.();
  };

  const teclas = (e) => {
    if (e.key === 'ArrowDown' && resultados.length) {
      e.preventDefault();
      setActivo((i) => Math.min(i + 1, resultados.length - 1));
    } else if (e.key === 'ArrowUp' && resultados.length) {
      e.preventDefault();
      setActivo((i) => Math.max(i - 1, 0));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      ir(resultados[activo]);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      if (texto) cambiar('');
      else onCerrar?.();
    }
  };

  return (
    <div className={styles.buscador}>
      <div className={styles.campo}>
        <Search size={14} aria-hidden="true" className={styles.icono} />
        <input
          type="search"
          role="combobox"
          aria-label="Buscar en el menú"
          aria-keyshortcuts="/"
          aria-expanded={buscando}
          aria-controls={buscando ? listaId : undefined}
          aria-activedescendant={buscando && resultados[activo] ? `${listaId}-${activo}` : undefined}
          aria-autocomplete="list"
          placeholder="Buscar en el menú ( / )"
          className={styles.input}
          ref={inputRef}
          value={texto}
          onChange={(e) => cambiar(e.target.value)}
          onKeyDown={teclas}
          autoFocus={autoFocus}
        />
      </div>
      {buscando && (
        <ul id={listaId} role="listbox" aria-label="Resultados del menú" className={styles.lista}>
          {resultados.map((resultado, i) => (
            <li
              key={resultado.item.path}
              id={`${listaId}-${i}`}
              role="option"
              aria-selected={i === activo}
              className={styles.opcion}
              data-activo={i === activo}
              onMouseEnter={() => setActivo(i)}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => ir(resultado)}
            >
              <span className={styles.etiqueta}>{resultado.item.label}</span>
              <span className={styles.seccion}>{resultado.seccion.title}</span>
            </li>
          ))}
        </ul>
      )}
      {buscando && resultados.length === 0 && (
        <p role="status" className={styles.vacio}>
          No hay pantallas con &quot;{texto.trim()}&quot;.
        </p>
      )}
    </div>
  );
}
