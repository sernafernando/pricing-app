/**
 * The Notebooks and PCs views of Tienda's new view (catalogo-notebooks-pcs L3-L6): one column per spec of the ABM,
 * one row per item base with its variants in a spoiler, the cells where a variant differs from its base marked.
 *
 * Owner L3: "una vista que tenga cada columna como procesador, mother, ram, disco, so, entonces ves por columnas que
 * es cada uno, agrupados por el item base y cada variante dentro de un spoiler". The groups and specs come from
 * `GET /catalogo-equipos`; each row is the product's Tienda row (prices, costs, panel), so it shows and edits like
 * any Tienda row.
 */
import { ChevronDown, ChevronRight } from 'lucide-react';
import styles from './CatalogoEquipos.module.css';

const SIN_VALOR = '—';

/** A spec value as read: a number with its unit (`16 GB`, `15.6"`), a text as is, nothing as a dash. */
export function formatoSpec(columna, valor) {
  if (valor === null || valor === undefined || valor === '') return SIN_VALOR;
  if (columna.tipo !== 'numerico' || !columna.unidad) return String(valor);
  return columna.unidad === 'pulgadas' ? `${valor}"` : `${valor} ${columna.unidad}`;
}

/**
 * The table's rows: each group's base and, when its spoiler is open, its variants right under it. A row is the
 * product's Tienda row plus `_equipo` (its specs, whether it is a base, its base's specs); a product the Tienda
 * listing did not give is left out.
 *
 * @param {Array<{base: object, variantes: Array<object>}>} grupos The catalog page.
 * @param {Array<object>} productos The Tienda rows of those products.
 * @param {Set<number>} abiertos The bases whose spoiler is open.
 */
export function filasDeEquipos(grupos, productos, abiertos) {
  const porId = new Map(productos.map((p) => [p.item_id, p]));
  const filas = [];
  for (const { base, variantes } of grupos) {
    const filaBase = porId.get(base.item_id);
    if (!filaBase) continue;
    const abierto = abiertos.has(base.item_id);
    filas.push({
      ...filaBase,
      _equipo: { esBase: true, variantes: variantes.length, abierto, specs: base.specs, coincide: base.coincide },
    });
    if (!abierto) continue;
    for (const v of variantes) {
      const fila = porId.get(v.item_id);
      if (!fila) continue;
      filas.push({
        ...fila,
        _equipo: { esBase: false, baseId: base.item_id, specs: v.specs, specsBase: base.specs, coincide: v.coincide },
      });
    }
  }
  return filas;
}

/**
 * The bases whose spoiler is open: the ones the user opened (`spoilers`, item_id -> open); the rest are open while a
 * search or filter is on and a variant matches it, so the spoiler shows which variant did.
 */
export function abiertosDe(grupos, spoilers, hayFiltro) {
  const abiertos = new Set();
  for (const { base, variantes } of grupos) {
    const porDefecto = hayFiltro && variantes.some((v) => v.coincide);
    if (spoilers.get(base.item_id) ?? porDefecto) abiertos.add(base.item_id);
  }
  return abiertos;
}

/** Every product id of the catalog page (bases and all their variants): the Tienda rows the view asks for. */
export function idsDeEquipos(grupos) {
  return grupos.flatMap(({ base, variantes }) => [base.item_id, ...variantes.map((v) => v.item_id)]);
}

/** A spec cell: a variant's value marked when it differs from its base's, dimmed when it repeats it. */
function celdaSpec(columna, equipo) {
  const valor = equipo.specs?.[columna.nombre];
  const texto = formatoSpec(columna, valor);
  if (equipo.esBase) return <span className={styles.spec}>{texto}</span>;
  const igual = (valor ?? null) === (equipo.specsBase?.[columna.nombre] ?? null);
  return (
    <span
      className={igual ? styles.igual : styles.distinto}
      data-diff={igual ? 'igual' : 'distinto'}
      title={igual ? 'Igual que el modelo base' : 'Distinto del modelo base'}
    >
      {texto}
    </span>
  );
}

/** One TableShell column per spec (`spec_<campo>`), grouped by component (Procesador, Memoria, ...). */
export function columnasDeSpecs(columnas) {
  return columnas.map((columna) => ({
    key: `spec_${columna.nombre}`,
    header: columna.etiqueta,
    label: `${columna.grupo}: ${columna.etiqueta}`,
    group: columna.grupo,
    width: columna.tipo === 'numerico' ? 90 : 120,
    align: columna.tipo === 'numerico' ? 'right' : undefined,
    render: (fila) => (fila._equipo ? celdaSpec(columna, fila._equipo) : null),
  }));
}

/**
 * The Código column of a base with variants gets the spoiler's toggle in front of the code; a variant's code is
 * indented under its base (`getRowDepth`).
 */
export function conSpoiler(columnaCodigo, onAlternar) {
  return {
    ...columnaCodigo,
    render: (fila) => {
      const equipo = fila._equipo;
      const contenido = columnaCodigo.render(fila);
      if (!equipo?.esBase || !equipo.variantes) return contenido;
      const etiqueta = `${equipo.abierto ? 'Ocultar' : 'Ver'} ${equipo.variantes} variante${equipo.variantes === 1 ? '' : 's'}`;
      return (
        <span className={styles.codigoBase}>
          <button
            type="button"
            className={styles.spoiler}
            aria-expanded={equipo.abierto}
            aria-label={etiqueta}
            title={etiqueta}
            onClick={(event) => {
              event.stopPropagation();
              onAlternar(fila.item_id);
            }}
          >
            {equipo.abierto ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
            <span className={styles.cantidad}>{equipo.variantes}</span>
          </button>
          {contenido}
        </span>
      );
    },
  };
}
