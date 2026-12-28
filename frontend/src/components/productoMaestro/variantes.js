import { bodySpecs, specActual } from './fichaEdits';

/** "1 variante" / "12 variantes". */
export const plural = (n) => `${n} ${n === 1 ? 'variante' : 'variantes'}`;

/** How a variant is named next to its base: the end of its code, or all of it when it does not start with the base's. */
export const corto = (variante, base) => (variante.sufijo && variante.codigo.startsWith(`${base}-`) ? `-${variante.sufijo}` : variante.codigo);

/** The same, when only its code is at hand. */
export const cortoDe = (codigo, base) => (codigo?.startsWith(`${base}-`) ? codigo.slice(base.length) : codigo);

/** A size in GB as people say it: 1024 is "1 TB". */
export const gb = (value) => (value >= 1024 && value % 1024 === 0 ? `${value / 1024} TB` : `${value} GB`);

/** A spec's value with its unit; null when it is empty. */
export function valorSpec(campo, valor, unidad) {
  if (valor == null || valor === '') return null;
  if (campo.endsWith('_gb') && !Number.isNaN(Number(valor))) return gb(Number(valor));
  return unidad ? `${valor} ${unidad}` : String(valor);
}

/** The unit a spec is shown with, from `/producto-specs/campos` by field name. */
export const unidadDe = (info, campo) => (info?.[campo]?.unidad === 'pulgadas' ? 'pulg.' : info?.[campo]?.unidad);

/** "Windows Home", "FreeDOS". */
export const sistema = ({ so_nombre: nombre, so_edicion: edicion }) => (nombre ? [nombre, edicion].filter(Boolean).join(' ') : null);

/**
 * What saving a base's edits does to its variants, one row per changed field: `cambian`, the variants that take the new
 * value, and `siguen`, the ones that keep theirs because their code, their title or a person says it. `vacia`: the base
 * is left without the value, so each variant goes back to what it says itself.
 */
export function impacto(specs, edits) {
  const siguen = (specs.variantes ?? []).filter((v) => v.hereda);
  const body = siguen.length ? bodySpecs(specs.campos, edits) : null;
  if (!body) return [];
  return specs.campos
    .filter((c) => c.campo in body.valores || c.campo in body.no_aplica)
    .map((campo) => {
      const nuevo = specActual(campo, edits);
      return {
        campo,
        nuevo: nuevo.na ? null : body.valores[campo.campo] ?? null,
        noAplica: nuevo.na,
        vacia: !nuevo.na && body.valores[campo.campo] == null,
        cambian: siguen.filter((v) => !v.fijos.includes(campo.campo)),
        siguen: siguen.filter((v) => v.fijos.includes(campo.campo)),
      };
    });
}

/** "Memoria: 24 GB, Sistema operativo: Windows": the values that would be left empty. */
export function loQuePierde(cambios, info) {
  return cambios
    .filter((c) => c.nuevo == null)
    .map((c) => `${c.grupo}: ${valorSpec(c.campo, c.hoy, unidadDe(info, c.campo))}`)
    .join(', ');
}
