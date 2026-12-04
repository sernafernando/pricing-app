// Accents and case never decide a match: "perez" finds "Pérez". One character in, one character out, so an index in
// the folded text is the same index in the original.
const plegar = (texto) =>
  [...texto].map((c) => (c.normalize('NFD').replace(/[̀-ͯ]/g, '') || c).toLowerCase().slice(0, 1)).join('');

/**
 * `texto` with every occurrence of `buscado` wrapped in <mark> (the linker's results, artboard 03). Without a match,
 * the text as it is.
 */
export default function resaltar(texto, buscado) {
  const aguja = plegar(buscado ?? '');
  if (!texto || !aguja) return texto;
  const pajar = plegar(texto);
  const partes = [];
  let desde = 0;
  for (let i = pajar.indexOf(aguja); i !== -1; i = pajar.indexOf(aguja, desde)) {
    if (i > desde) partes.push(texto.slice(desde, i));
    partes.push(<mark key={i}>{texto.slice(i, i + aguja.length)}</mark>);
    desde = i + aguja.length;
  }
  if (partes.length === 0) return texto;
  if (desde < texto.length) partes.push(texto.slice(desde));
  return partes;
}
