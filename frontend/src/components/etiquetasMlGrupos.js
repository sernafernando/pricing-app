// Grouping of the Preparación → Etiquetas ML shipments: size, then (optionally) zone and address type, then product
// (or "varios").

export const TAMANOS = [
  { key: 'chico', label: 'Chico' },
  { key: 'mediano', label: 'Mediano' },
  { key: 'grande', label: 'Grande' },
  { key: 'sin_medidas', label: 'Sin medidas' },
];
// Zone = cordón of the buyer's zip code; only Flex and Turbo have one.
export const ZONAS = [
  { key: 'caba', label: 'CABA' },
  { key: 'cordon_1', label: 'Cordón 1' },
  { key: 'cordon_2', label: 'Cordón 2' },
  { key: 'cordon_3', label: 'Cordón 3' },
  { key: 'interior', label: 'Interior / sin zona' },
];
export const DOMICILIOS = [
  { key: 'comercial', label: 'Comercial' },
  { key: 'particular', label: 'Particular' },
  { key: 'sin_dato', label: 'Sin dato' },
];
export const TIPOS_CON_ZONA = ['flex', 'turbo'];
export const VARIOS = 'varios';

const etiqueta = (lista, key) => lista.find((x) => x.key === key)?.label ?? null;
export const zonaLabel = (key) => etiqueta(ZONAS, key);
export const domicilioLabel = (key) => etiqueta(DOMICILIOS, key);

export const unidades = (envios) => envios.reduce((total, e) => total + e.unidades, 0);

// Product (or "varios") -> shipments, keeping the API's order (oldest first); "varios" last.
function productosDe(envios) {
  const grupos = new Map();
  envios.forEach((e) => {
    if (!grupos.has(e.grupo)) {
      const nombre = e.grupo === VARIOS ? 'Varios productos' : `${e.grupo} — ${e.productos[0]?.descripcion ?? ''}`;
      grupos.set(e.grupo, { key: e.grupo, nombre, envios: [] });
    }
    grupos.get(e.grupo).envios.push(e);
  });
  return [...grupos.values()].sort(
    (a, b) => (a.key === VARIOS) - (b.key === VARIOS) || b.envios.length - a.envios.length,
  );
}

// The extra levels a shipment falls in, in display order; a shipment without zone has no zone level.
function niveles(e, { zona, domicilio }) {
  const partes = [];
  if (zona && e.zona) partes.push({ orden: ZONAS.findIndex((z) => z.key === e.zona), key: e.zona, label: zonaLabel(e.zona) });
  if (domicilio) {
    const d = e.domicilio ?? 'sin_dato';
    partes.push({ orden: DOMICILIOS.findIndex((x) => x.key === d), key: d, label: domicilioLabel(d) });
  }
  return partes;
}

function subgruposDe(envios, opciones) {
  const grupos = new Map();
  envios.forEach((e) => {
    const partes = niveles(e, opciones);
    const key = partes.map((p) => p.key).join('|');
    if (!grupos.has(key)) {
      const label = partes.length ? partes.map((p) => p.label).join(' · ') : null;
      grupos.set(key, { key, label, orden: partes.map((p) => p.orden), envios: [] });
    }
    grupos.get(key).envios.push(e);
  });
  const porOrden = (a, b) => {
    for (let i = 0; i < Math.max(a.orden.length, b.orden.length); i += 1) {
      if ((a.orden[i] ?? -1) !== (b.orden[i] ?? -1)) return (a.orden[i] ?? -1) - (b.orden[i] ?? -1);
    }
    return 0;
  };
  return [...grupos.values()].sort(porOrden).map(({ key, label, envios: lista }) => ({
    key,
    label,
    envios: lista,
    productos: productosDe(lista),
  }));
}

// Size -> [zone] -> [address type] -> product. The optional levels are added only when asked for; without them each
// size has a single unlabeled subgroup, the same view as before.
export function agrupar(envios, opciones = {}) {
  return TAMANOS.map(({ key, label }) => {
    const delTamano = envios.filter((e) => e.tamano === key);
    return {
      key,
      label,
      envios: delTamano,
      productos: productosDe(delTamano),
      subgrupos: subgruposDe(delTamano, opciones),
    };
  }).filter((t) => t.envios.length > 0);
}
