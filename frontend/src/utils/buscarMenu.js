/**
 * Menu search (owner: "hay que hacer un buscador para el menú porque ya está complicado encontrar todo"): finds menu
 * entries by label, section or keywords, ignoring accents and case. Every word typed must match one of them.
 * Order: labels that start with the text, then labels that contain it, then section or keyword matches; ties keep
 * the menu's order.
 */

export const normalizar = (texto) =>
  String(texto ?? '')
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .trim();

export function buscarEnMenu(secciones, consulta, claves = {}) {
  const texto = normalizar(consulta);
  if (!texto) return [];
  const palabras = texto.split(/\s+/);
  const resultados = [];
  let orden = 0;
  for (const seccion of secciones) {
    const titulo = normalizar(seccion.title);
    for (const item of seccion.items) {
      orden += 1;
      const etiqueta = normalizar(item.label);
      const extras = [titulo, ...(claves[item.path] || []).map(normalizar)];
      if (!palabras.every((p) => etiqueta.includes(p) || extras.some((e) => e.includes(p)))) continue;
      const rango = etiqueta.startsWith(texto) ? 0 : etiqueta.includes(texto) ? 1 : 2;
      resultados.push({ item, seccion, rango, orden });
    }
  }
  return resultados
    .sort((a, b) => a.rango - b.rango || a.orden - b.orden)
    .map(({ item, seccion }) => ({ item, seccion }));
}
