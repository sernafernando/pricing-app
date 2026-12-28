import { useEffect, useRef, useState } from 'react';
import { productoSpecsAPI } from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import { corto, gb, impacto, loQuePierde, plural, sistema, unidadDe, valorSpec } from './variantes';
import { ConfirmarHerencia, HistorialHerencia } from './HerenciaVariantes';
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

/** The "Sigue a la base" check of one variant; one that cannot follow it says why. */
function Sigue({ variante, marcada, bloqueo, editable, onMarcar, onAbrir }) {
  const pendiente = marcada !== variante.hereda;
  return (
    <span className={s.sigue}>
      <input
        type="checkbox"
        className={m.chk}
        aria-label={`Sigue a la base: ${variante.codigo ?? variante.item_id}`}
        checked={marcada}
        disabled={!editable || (bloqueo != null && !variante.hereda)}
        onChange={(e) => onMarcar(e.target.checked)}
      />
      {pendiente && <span className={s.pendiente}>Sin confirmar</span>}
      {bloqueo && !variante.hereda && (
        <span className={s.motivo}>
          {bloqueo.texto}
          {bloqueo.cargar && <CargarAMano variante={variante} onAbrir={onAbrir} />}
        </span>
      )}
    </span>
  );
}

function Fila({ variante, base, onAbrir, sigue }) {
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
      <td>{sigue}</td>
    </tr>
  );
}

/** Why a variant cannot follow its base, from its preview; null when it can. */
function motivo(previa, variante, info) {
  if (previa?.bloqueo === 'sobrante') return { texto: 'Es un sobrante con FreeDOS: no sigue a la base' };
  if (previa?.bloqueo !== 'sin_entender') return null;
  const que = variante.sufijo ? `No se entiende «${variante.sufijo}»` : 'El código no dice qué cambia';
  return { texto: `${que}: perdería ${loQuePierde(previa.cambios, info)}`, cargar: true };
}

const vacia = { clave: null, datos: null, error: null };

/** The preview of following the base for these variants, asked again when they or the base's specs change. */
function usePrevia(specs, ids) {
  const [estado, setEstado] = useState(vacia);
  const clave = ids.join(',');
  const [intento, setIntento] = useState(0);
  const pedido = useRef(0);
  useEffect(() => {
    if (!clave) return undefined;
    const turno = ++pedido.current;
    const vigente = () => turno === pedido.current;
    productoSpecsAPI
      .previaHerencia(specs.item_id, clave.split(',').map(Number))
      .then(({ data }) => vigente() && setEstado({ clave, specs, datos: data, error: null }))
      .catch(
        (err) => vigente() && setEstado({ clave, specs, datos: null, error: apiErrorMessage(err, 'No se pudo ver qué cambiaría. Probá de nuevo.') }),
      );
    return () => {
      pedido.current += 1;
    };
  }, [specs, clave, intento]);
  const reintentar = () => {
    setEstado(vacia);
    setIntento((n) => n + 1);
  };
  return { ...(estado.clave === clave && estado.specs === specs ? estado : vacia), reintentar };
}

/**
 * The ficha's "Variantes" tab of a base notebook (abm-variantes, the approved mock): each variant with what its code
 * changes, and whether it follows the base. Checking or unchecking it shows what would change; nothing is written
 * until it is confirmed. A code that is not understood, or that contradicts the product's title, is marked for a
 * person to load.
 *
 * @param {object} props
 * @param {object} props.specs The read of `GET /producto-specs/{item_id}` of the base.
 * @param {Record<string, object>} [props.info] `/producto-specs/campos` by field name (the units).
 * @param {(itemId: number) => void} [props.onAbrir] Opens a variant's specs.
 * @param {(specs: object) => void} [props.onSpecs] Receives the base's specs after a change.
 */
export default function FichaVariantes({ specs, info, onAbrir, onSpecs }) {
  const base = Object.fromEntries(specs.campos.map((c) => [c.campo, c.valor]));
  const editable = Boolean(specs.can_edit && onSpecs);
  // What the person checked or unchecked and did not confirm yet, by variant.
  const [marcas, setMarcas] = useState({});
  const [enviando, setEnviando] = useState(false);
  const [error, setError] = useState(null);

  const sueltas = specs.variantes.filter((v) => !v.hereda);
  const motivos = usePrevia(specs, editable ? sueltas.map((v) => v.item_id) : []);
  const bloqueos = Object.fromEntries(
    sueltas.map((v) => [v.item_id, motivo(motivos.datos?.variantes.find((p) => p.item_id === v.item_id), v, info)]),
  );
  const marcada = (v) => marcas[v.item_id] ?? v.hereda;
  const seguir = specs.variantes.filter((v) => !v.hereda && marcada(v));
  const dejar = specs.variantes.filter((v) => v.hereda && !marcada(v));
  const previa = usePrevia(specs, seguir.map((v) => v.item_id));

  const posibles = specs.variantes.filter((v) => v.hereda || !bloqueos[v.item_id]);
  const todas = posibles.length > 0 && posibles.every(marcada);
  const algunas = !todas && posibles.some(marcada);
  // Until it is known which ones cannot follow, the whole family cannot be checked at once.
  const sabe = !sueltas.length || motivos.datos != null;

  const marcar = (variantes, valor) => {
    setError(null);
    setMarcas((prev) => ({ ...prev, ...Object.fromEntries(variantes.map((v) => [v.item_id, valor])) }));
  };
  const cancelar = () => {
    setMarcas({});
    setError(null);
  };
  const enviar = async (pedir, siFalla) => {
    if (enviando) return;
    setEnviando(true);
    setError(null);
    try {
      onSpecs((await pedir()).data);
      setMarcas({});
    } catch (err) {
      setError(apiErrorMessage(err, siFalla));
      // Someone changed the data meanwhile: what is on screen, and what would change, is asked again.
      if (err?.response?.status === 409) {
        await productoSpecsAPI
          .leer(specs.item_id)
          .then(({ data }) => onSpecs(data))
          .catch(() => {});
      }
    } finally {
      setEnviando(false);
    }
  };
  const confirmar = () =>
    enviar(
      () =>
        productoSpecsAPI.cambiarHerencia(specs.item_id, {
          seguir: seguir.map((v) => v.item_id),
          dejar: dejar.map((v) => v.item_id),
          codigo: seguir.length ? previa.datos.codigo : null,
        }),
      'No se pudo guardar. No cambió ninguna variante. Probá de nuevo.',
    );
  const deshacer = (evento) =>
    enviar(() => productoSpecsAPI.deshacerHerencia(specs.item_id, evento.id), 'No se pudo deshacer. Probá de nuevo.');

  return (
    <div className={f.cuerpo}>
      <section className={f.seccion}>
        <p className={s.regla}>
          Lo que viene después del guion es lo que cambia. En las que siguen a la base, todo lo demás es igual a la base.
        </p>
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
                <th scope="col">
                  <label className={s.sigueTodas}>
                    <input
                      type="checkbox"
                      className={m.chk}
                      aria-label="Todas siguen a la base"
                      ref={(el) => {
                        if (el) el.indeterminate = algunas;
                      }}
                      checked={todas}
                      disabled={!editable || !sabe || !posibles.length || enviando}
                      onChange={() => marcar(posibles, !todas)}
                    />
                    Sigue a la base
                  </label>
                </th>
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
                <Fila
                  key={v.item_id}
                  variante={v}
                  base={base}
                  onAbrir={onAbrir}
                  sigue={
                    <Sigue
                      variante={v}
                      marcada={marcada(v)}
                      bloqueo={bloqueos[v.item_id]}
                      editable={editable && !enviando && (v.hereda || sabe)}
                      onMarcar={(valor) => marcar([v], valor)}
                      onAbrir={onAbrir}
                    />
                  }
                />
              ))}
            </tbody>
          </table>
        </div>
        {motivos.error && (
          <p className={m.feedback} role="alert">
            {motivos.error}{' '}
            <button type="button" className={m.lnk} onClick={motivos.reintentar}>
              Reintentar
            </button>
          </p>
        )}
        {error && (
          <p className={m.feedback} role="alert">
            {error}
          </p>
        )}
        {(seguir.length > 0 || dejar.length > 0) && (
          <ConfirmarHerencia
            codigoBase={specs.codigo}
            info={info}
            seguir={seguir}
            dejar={dejar}
            previa={previa}
            enviando={enviando}
            onConfirmar={confirmar}
            onCancelar={cancelar}
          />
        )}
        <HistorialHerencia specs={specs} editable={editable} enviando={enviando} onDeshacer={deshacer} />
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
          const unidad = unidadDe(info, campo.campo);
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
