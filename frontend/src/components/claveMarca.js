// Key of a brand in the Setup Markups multiple selection (one per comp_id + brand_id).
export const claveMarca = (brand) => `${brand.comp_id}-${brand.brand_id}`;

// A markup as the rest of the app prints it (es-AR): 12.5 -> "12,5"; with the sign, "12,5 %".
export const formatoNumero = (valor) => Number(valor).toLocaleString('es-AR', { maximumFractionDigits: 2 });
export const formatoPorcentaje = (valor) => `${formatoNumero(valor)} %`;
