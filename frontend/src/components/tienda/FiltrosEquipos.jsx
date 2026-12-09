/**
 * The filters of the Notebooks / PCs views (owner L4: "es procesador, marca y eso deriva en modelo también, lo mismo
 * con el resto de componentes disponibles"): one button per component with data, opening its fields side by side in
 * cascade order (Marca, Línea, Modelo). Each option says how many products have it with the other filters applied,
 * and one no product has is hidden unless picked, so picking Intel leaves only Intel models; values of one field add up. Plus "Con stock" and "Limpiar filtros".
 */
import { useEffect, useRef, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { formatoSpec } from './catalogoEquipos';
import styles from './CatalogoEquipos.module.css';

const BOTON = 'btn-tesla outline-subtle-primary sm';

/**
 * The facets by component, in the server's (column) order, with only the values some product has under the other
 * filters, plus the picked ones (so they can be dropped). A field, or a component, left with none is not shown.
 */
function porComponente(facetas) {
  const grupos = new Map();
  for (const completa of facetas) {
    const opciones = completa.opciones.filter((o) => o.cantidad > 0 || o.seleccionado);
    if (!opciones.length) continue;
    const faceta = { ...completa, opciones };
    if (!grupos.has(faceta.grupo)) grupos.set(faceta.grupo, []);
    grupos.get(faceta.grupo).push(faceta);
  }
  return [...grupos.entries()];
}

function Componente({ nombre, facetas, unidades, abierto, onAbrir, onToggle }) {
  const elegidos = facetas.reduce((n, f) => n + f.opciones.filter((o) => o.seleccionado).length, 0);
  return (
    <div className={styles.componente}>
      <button type="button" className={BOTON} aria-expanded={abierto} onClick={onAbrir}>
        {nombre}
        {elegidos > 0 && <span className={styles.badge}>{elegidos}</span>}
        <ChevronDown size={14} aria-hidden="true" />
      </button>
      {abierto && (
        <div className={styles.popover} role="group" aria-label={nombre}>
          {facetas.map((faceta) => (
            <div key={faceta.campo} className={styles.campo}>
              <h4>{faceta.etiqueta}</h4>
              {faceta.opciones.map((opcion) => {
                const texto = formatoSpec({ tipo: unidades[faceta.campo] ? 'numerico' : 'categorico', unidad: unidades[faceta.campo] }, opcion.valor);
                return (
                  <label key={String(opcion.valor)} className={styles.opcion} data-vacia={opcion.cantidad ? undefined : ''}>
                    <input
                      type="checkbox"
                      checked={opcion.seleccionado}
                      onChange={() => onToggle(faceta.campo, opcion.valor)}
                    />
                    {`${texto} (${opcion.cantidad})`}
                  </label>
                );
              })}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * @param {object} props
 * @param {Array<object>} props.facetas `GET /catalogo-equipos` facets.
 * @param {Record<string, string>} props.unidades The unit of each numeric field (`{ram_gb: 'GB'}`).
 * @param {boolean} props.conStock
 * @param {(campo: string, valor: string|number) => void} props.onToggle Picks or drops one value.
 * @param {(on: boolean) => void} props.onConStock
 * @param {() => void} props.onLimpiar
 */
export default function FiltrosEquipos({ facetas, unidades, conStock, onToggle, onConStock, onLimpiar }) {
  const [abierto, setAbierto] = useState(null);
  const raiz = useRef(null);
  // A click outside or Esc closes the open component.
  useEffect(() => {
    if (!abierto) return undefined;
    const fuera = (event) => {
      if (!raiz.current?.contains(event.target)) setAbierto(null);
    };
    const esc = (event) => {
      if (event.key !== 'Escape') return;
      // This Esc closes the popover only, not Tienda's panel or navigation too.
      event.stopPropagation();
      setAbierto(null);
    };
    document.addEventListener('mousedown', fuera);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('mousedown', fuera);
      document.removeEventListener('keydown', esc);
    };
  }, [abierto]);

  return (
    <div ref={raiz} className={styles.filtros} role="group" aria-label="Filtros por componente">
      <label className={styles.opcion}>
        <input type="checkbox" checked={conStock} onChange={(e) => onConStock(e.target.checked)} />
        Con stock
      </label>
      {porComponente(facetas).map(([nombre, campos]) => (
        <Componente
          key={nombre}
          nombre={nombre}
          facetas={campos}
          unidades={unidades}
          abierto={abierto === nombre}
          onAbrir={() => setAbierto((actual) => (actual === nombre ? null : nombre))}
          onToggle={onToggle}
        />
      ))}
      <button type="button" className={BOTON} onClick={onLimpiar}>Limpiar filtros</button>
    </div>
  );
}
