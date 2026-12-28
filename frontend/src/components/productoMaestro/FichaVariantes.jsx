import { corto, gb, impacto, plural, sistema, valorSpec } from './variantes';
import m from './maestro.module.css';
import f from './Ficha.module.css';
import s from './FichaVariantes.module.css';

const COLUMNAS = [
  { campo: 'ram_gb', etiqueta: 'RAM', valor: (v) => (v.ram_gb == null ? null : gb(v.ram_gb)) },
  { campo: 'disco_gb', etiqueta: 'Disco', valor: (v) => (v.disco_gb == null ? null : gb(v.disco_gb)) },
  { campo: 'so_nombre', etiqueta: 'Sistema', valor: sistema },
];

const problema = (v) => (v.contradice ? 'El código dice Windows y el título, FreeDOS' : v.sufijo ? `No se entiende «${v.sufijo}»` : 'El código no dice qué cambia');

/** A variant's code with what it changes in bold. */
export function CodigoVariante({ variante: { codigo, sufijo } }) {
  if (!sufijo || !codigo?.endsWith(`-${sufijo}`)) return codigo;
  return (
    <>
      {codigo.slice(0, -(sufijo.length + 1))}
      <b>{`-${sufijo}`}</b>
    </>
  );
}

function CargarAMano({ variante, onAbrir }) {
  if (!onAbrir) return null;
  return (
    <button type="button" className={m.lnk} aria-label={`Cargar a mano ${variante.codigo}`} onClick={() => onAbrir(variante.item_id)}>
      Cargar a mano
    </button>
  );
}

function Fila({ variante, base, onAbrir }) {
  const faltan = COLUMNAS.filter((c) => variante.faltan.includes(c.campo));
  const aviso = (
    <span className={s.falta}>
      <span className={s.problema}>{variante.contradice ? 'El título dice FreeDOS' : problema(variante)}</span>
      <CargarAMano variante={variante} onAbrir={onAbrir} />
    </span>
  );
  return (
    <tr>
      <th scope="row" className={`${m.mono} ${s.codigo}`}>
        <CodigoVariante variante={variante} />
      </th>
      {faltan.length === COLUMNAS.length ? (
        <td colSpan={COLUMNAS.length}>{aviso}</td>
      ) : (
        COLUMNAS.map((columna) => {
          const valor = columna.valor(variante);
          if (faltan[0] === columna) return <td key={columna.campo}>{aviso}</td>;
          const cambia = variante.nombra.includes(columna.campo) || valor !== columna.valor(base);
          return (
            <td key={columna.campo}>
              <span className={valor != null && cambia ? s.cambia : s.igual}>{valor ?? 'Sin dato'}</span>
            </td>
          );
        })
      )}
      <td className={s.igual}>{variante.hereda ? 'Igual a la base' : 'Todavía no sigue a la base'}</td>
    </tr>
  );
}

/**
 * The ficha's "Variantes" tab of a base notebook (abm-variantes, the approved mock): each variant with what its code
 * changes. A code that is not understood, or that contradicts the product's title, is marked for a person to load.
 *
 * @param {object} props
 * @param {object} props.specs The read of `GET /producto-specs/{item_id}` of the base.
 * @param {(itemId: number) => void} [props.onAbrir] Opens a variant's specs.
 */
export default function FichaVariantes({ specs, onAbrir }) {
  const base = Object.fromEntries(specs.campos.map((c) => [c.campo, c.valor]));
  return (
    <div className={f.cuerpo}>
      <section className={f.seccion}>
        <p className={s.regla}>Lo que viene después del guion es lo que cambia. Todo lo demás es igual a la base.</p>
        <div className={s.scroll}>
          <table className={s.tabla} aria-label="Variantes">
            <thead>
              <tr>
                <th scope="col">Código</th>
                {COLUMNAS.map((c) => (
                  <th key={c.campo} scope="col">
                    {c.etiqueta}
                  </th>
                ))}
                <th scope="col">Resto de las specs</th>
              </tr>
            </thead>
            <tbody>
              <tr className={s.filaBase}>
                <th scope="row" className={`${m.mono} ${s.codigo}`}>
                  {specs.codigo}
                </th>
                {COLUMNAS.map((c) => (
                  <td key={c.campo}>{c.valor(base) ?? 'Sin dato'}</td>
                ))}
                <td>Base</td>
              </tr>
              {specs.variantes.map((v) => (
                <Fila key={v.item_id} variante={v} base={base} onAbrir={onAbrir} />
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

/** What a base's unsaved edits will correct in its variants; nothing while there is nothing to correct. */
export function ImpactoEnVariantes({ specs, info, edits }) {
  const filas = impacto(specs, edits);
  if (!filas.length) return null;
  const total = filas[0].cambian.length + filas[0].siguen.length;
  return (
    <section className={s.aviso} aria-label="Cambios en las variantes" aria-live="polite">
      <p className={s.avisoTitulo}>Al guardar también se corrigen las variantes</p>
      <dl className={s.impacto}>
        {filas.map(({ campo, nuevo, noAplica, vacia, cambian, siguen }) => {
          const unidad = info[campo.campo]?.unidad === 'pulgadas' ? 'pulg.' : info[campo.campo]?.unidad;
          const antes = valorSpec(campo.campo, campo.valor, unidad) ?? 'sin dato';
          const despues = noAplica ? 'no aplica' : valorSpec(campo.campo, nuevo, unidad) ?? 'sin dato';
          return (
            <div key={campo.campo} className={s.impactoFila}>
              <dt>{`${campo.grupo}: ${campo.etiqueta}`}</dt>
              <dd className={m.mono}>{`${antes} → ${despues}`}</dd>
              <dd>
                {cambian.length === 0
                  ? 'Ninguna variante'
                  : cambian.length === total
                    ? `${total === 1 ? 'La' : 'Las'} ${plural(total)}`
                    : `${plural(cambian.length)}: ${cambian.map((v) => corto(v, specs.codigo)).join(', ')}`}
                {vacia && cambian.length > 0 && <span className={s.siguen}>Cada una vuelve a su propio dato, si lo tiene</span>}
                {siguen.length > 0 && <span className={s.siguen}>{`No cambian: ${siguen.map((v) => corto(v, specs.codigo)).join(', ')}`}</span>}
              </dd>
            </div>
          );
        })}
      </dl>
    </section>
  );
}

/** Which base a variant follows and what its code says, on top of its specs. */
export function VarianteDe({ variante, campos, onAbrir }) {
  const valores = Object.fromEntries(campos.filter((c) => c.origen === 'codigo').map((c) => [c.campo, c.valor]));
  // Once a person loads what the code does not settle, there is nothing left to ask for.
  const falta = campos.some(
    (c) => variante.editables.includes(c.campo) && c.campo !== 'so_edicion' && c.valor == null && c.origen !== 'no_aplica',
  );
  const pide = falta && (!variante.entendido || variante.contradice);
  const resuelta = !pide && (!variante.entendido || variante.contradice);
  const dice = COLUMNAS.map((c) => c.valor(valores)).filter(Boolean).join(' · ');
  return (
    <div className={s.aviso}>
      <p>
        Variante de <span className={m.mono}>{variante.codigo}</span>.{' '}
        {pide && !variante.entendido && `${problema(variante)}: cargá a mano la RAM, el disco y el sistema. Lo demás se corrige en la base.`}
        {pide && variante.entendido && `${problema(variante)}: cargá a mano el sistema. Lo demás se corrige en la base.`}
        {resuelta && 'Lo que su código no resuelve ya está cargado a mano; lo demás se corrige en la base.'}
        {variante.entendido && !variante.contradice && (
          <>
            El código dice <strong>{dice}</strong>; lo demás se corrige en la base.
          </>
        )}
      </p>
      {onAbrir && (
        <button type="button" className={`${m.btn} ${m.btnSecondary} ${m.btnSmall} ${s.abrir}`} onClick={() => onAbrir(variante.item_id)}>
          Abrir la base
        </button>
      )}
    </div>
  );
}
