/** Where the four points start on a photo nobody marked yet: about where the screen of an open notebook is. */
export const esquinasIniciales = ({ ancho, alto }) =>
  [
    [0.15, 0.08],
    [0.85, 0.08],
    [0.85, 0.55],
    [0.15, 0.55],
  ].map(([x, y]) => [Math.round(x * ancho), Math.round(y * alto)]);

const entre = (valor, maximo) => Math.round(Math.min(Math.max(valor, 0), maximo) * 10) / 10;

/** The corners with one of them moved to `punto`, never outside the photo. */
export const mover = (esquinas, indice, [x, y], { ancho, alto }) =>
  esquinas.map((esquina, i) => (i === indice ? [entre(x, ancho), entre(y, alto)] : esquina));
