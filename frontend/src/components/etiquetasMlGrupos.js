// Grouping of the Preparación → Etiquetas ML shipments: size, then product (or "varios").

export const TAMANOS = [
  { key: 'chico', label: 'Chico' },
  { key: 'mediano', label: 'Mediano' },
  { key: 'grande', label: 'Grande' },
  { key: 'sin_medidas', label: 'Sin medidas' },
];
export const VARIOS = 'varios';

export const unidades = (envios) => envios.reduce((total, e) => total + e.unidades, 0);

// Size -> product (or "varios") -> shipments, keeping the API's order (oldest first).
export function agrupar(envios) {
  return TAMANOS.map(({ key, label }) => {
    const delTamano = envios.filter((e) => e.tamano === key);
    const grupos = new Map();
    delTamano.forEach((e) => {
      if (!grupos.has(e.grupo)) {
        const nombre = e.grupo === VARIOS ? 'Varios productos' : `${e.grupo} — ${e.productos[0]?.descripcion ?? ''}`;
        grupos.set(e.grupo, { key: e.grupo, nombre, envios: [] });
      }
      grupos.get(e.grupo).envios.push(e);
    });
    const productos = [...grupos.values()].sort(
      (a, b) => (a.key === VARIOS) - (b.key === VARIOS) || b.envios.length - a.envios.length,
    );
    return { key, label, envios: delTamano, productos };
  }).filter((t) => t.envios.length > 0);
}
