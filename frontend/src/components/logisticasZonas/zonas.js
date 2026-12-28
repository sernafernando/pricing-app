import { normalizar } from '../../registry/permisosAcceso';

export const CORDONES = ['CABA', 'Cordón 1', 'Cordón 2', 'Cordón 3'];
export const SIN_CORDON = 'Sin asignar';
export const SIN_BARRIO = 'Sin barrio';

/** The same barrio whatever its accents, capitals and spaces. As the server's `clave_barrio`. */
export const claveBarrio = (nombre) => normalizar(nombre).replace(/\./g, ' ').split(/\s+/).filter(Boolean).join(' ');

const sumaEnvios = (cps) => cps.reduce((total, cp) => total + (cp.cantidad_envios || 0), 0);

/** The most used way of writing the barrio. */
function nombreMasUsado(cps) {
  const veces = new Map();
  cps.forEach(({ barrio }) => veces.set(barrio, (veces.get(barrio) || 0) + 1));
  return [...veces].sort((a, b) => b[1] - a[1])[0][0];
}

/**
 * The postal codes by cordón and, inside each one, by barrio. The ones without a cordón go first so nobody misses them;
 * "Sin barrio" goes last. The same name in two cordones is two barrios: they are never merged.
 */
export function agruparZonas(codigos) {
  const porCordon = new Map();
  codigos.forEach((cp) => {
    const cordon = cp.cordon || SIN_CORDON;
    if (!porCordon.has(cordon)) porCordon.set(cordon, new Map());
    const barrios = porCordon.get(cordon);
    const clave = cp.barrio ? claveBarrio(cp.barrio) : '';
    if (!barrios.has(clave)) barrios.set(clave, []);
    barrios.get(clave).push(cp);
  });
  const otros = [...porCordon.keys()].filter((cordon) => cordon !== SIN_CORDON && !CORDONES.includes(cordon)).sort();
  return [SIN_CORDON, ...CORDONES, ...otros]
    .filter((cordon) => porCordon.has(cordon))
    .map((cordon) => {
      const barrios = [...porCordon.get(cordon)]
        .map(([clave, cps]) => ({
          id: `${cordon}|${clave}`,
          clave,
          nombre: clave ? nombreMasUsado(cps) : SIN_BARRIO,
          cps,
          envios: sumaEnvios(cps),
        }))
        .sort((a, b) => (!a.clave) - (!b.clave) || a.nombre.localeCompare(b.nombre, 'es'));
      const cps = barrios.flatMap((barrio) => barrio.cps);
      return { id: cordon, nombre: cordon, barrios, cps, envios: sumaEnvios(cps) };
    });
}

/**
 * What a search leaves in sight: a barrio whose name matches keeps all its postal codes, any other only the ones that
 * match. `cps` stays whole (counts, renames and ticks are always of the whole group); `visibles` is what to draw.
 */
export function buscarEnZonas(cordones, busqueda) {
  const q = claveBarrio(busqueda);
  return cordones
    .map((cordon) => ({
      ...cordon,
      visibles: cordon.barrios
        .map((barrio) => ({
          ...barrio,
          visibles:
            !q || claveBarrio(barrio.nombre).includes(q)
              ? barrio.cps
              : barrio.cps.filter((cp) => cp.codigo_postal.toLowerCase().includes(q) || claveBarrio(cp.localidad).includes(q)),
        }))
        .filter((barrio) => barrio.visibles.length > 0),
    }))
    .filter((cordon) => cordon.visibles.length > 0);
}

/** Whether a logistics does all, some or none of these postal codes. */
export function estadoZona(cps, apagados) {
  const fuera = cps.filter((cp) => apagados.has(cp.codigo_postal)).length;
  if (fuera === 0) return 'todo';
  return fuera === cps.length ? 'nada' : 'parte';
}

export const plural = (n, uno, varios) => `${n.toLocaleString('es-AR')} ${n === 1 ? uno : varios}`;

/** How many barrios a cordón has: "Sin barrio" is not one. */
export const contarBarrios = (cordon) => plural(cordon.barrios.filter((barrio) => barrio.clave).length, 'barrio', 'barrios');
