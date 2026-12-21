const pesos = (monto) => `$${Number(monto).toLocaleString('es-AR', { maximumFractionDigits: 0 })}`;

/**
 * Tooltip of the badge: the range of the Clásica publications' shipping costs and the one the markup uses (the
 * product's cost: its PM choice, else the dearest of ALL its active publications).
 */
export function envioClasicaTitle({ minimo, maximo, usado }) {
  const usa = Math.round(usado) === Math.round(maximo) ? `el más alto (${pesos(maximo)})` : pesos(usado);
  return `Envíos entre ${pesos(minimo)} y ${pesos(maximo)} en sus publicaciones Clásica; el markup usa ${usa}.`;
}
