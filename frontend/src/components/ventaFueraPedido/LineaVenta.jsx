import { Trash2 } from 'lucide-react';
import { dinero } from '../ventasFueraPdf/formato';
import { comoPrecio, porcentaje, precioDe, problemaDe, subtotalDe } from '../../utils/ventaFueraPedido';
import styles from './LineaVenta.module.css';

const PRECIOS = [
  { campo: 'precio_gremio', nombre: 'Gremio' },
  { campo: 'precio_sugerido', nombre: 'Sugerido' },
];

/** One product of the sale. No price is put by default: one of Tienda's is tapped, or it is typed. */
export default function LineaVenta({ linea, mostrarProblema, onCambiar, onQuitar }) {
  const { producto } = linea;
  const nombre = producto.descripcion || producto.codigo;
  const precio = precioDe(linea);
  const problema = problemaDe(linea);
  const visible = problema && (mostrarProblema || producto.motivo || linea.precio.trim() !== '');
  const idProblema = `linea-${linea.clave}-problema`;
  const invalida = { 'aria-invalid': visible ? true : undefined, 'aria-describedby': visible ? idProblema : undefined };

  return (
    <li className={styles.linea}>
      <div className={styles.producto}>
        <span className={styles.nombre}>{nombre}</span>
        <span className={styles.codigo}>
          {producto.codigo} · IVA {porcentaje(producto.iva)}
        </span>
      </div>
      <button
        type="button"
        className={`btn-tesla ghost sm icon-only ${styles.quitar}`}
        aria-label={`Quitar ${nombre}`}
        title="Quitar"
        onClick={onQuitar}
      >
        <Trash2 size={16} aria-hidden="true" />
      </button>
      <label className={styles.campo}>
        <span>Cantidad</span>
        <input
          className={styles.cantidad}
          inputMode="numeric"
          aria-label={`Cantidad de ${nombre}`}
          value={linea.cantidad}
          onChange={(e) => onCambiar({ cantidad: e.target.value })}
        />
      </label>
      <div className={styles.campo}>
        <label htmlFor={`linea-${linea.clave}-precio`}>Precio sin IVA</label>
        <div className={styles.precios}>
          <input
            id={`linea-${linea.clave}-precio`}
            className={styles.precio}
            inputMode="decimal"
            aria-label={`Precio sin IVA de ${nombre}`}
            value={linea.precio}
            onChange={(e) => onCambiar({ precio: e.target.value })}
            // More than two decimals: show the rounded one, the one that is used.
            onBlur={() => precio !== null && /,\d{3}/.test(linea.precio) && onCambiar({ precio: comoPrecio(precio) })}
            {...invalida}
          />
          {PRECIOS.map(({ campo, nombre: lista }) => (
            <button
              key={campo}
              type="button"
              className="btn-tesla outline-subtle-primary sm"
              disabled={producto[campo] === null}
              title={producto[campo] === null ? `No tiene precio ${lista}` : `Usar el precio ${lista} de Tienda`}
              aria-label={`Usar ${lista} en ${nombre}`}
              onClick={() => onCambiar({ precio: comoPrecio(producto[campo]) })}
            >
              {lista} {dinero(producto[campo])}
            </button>
          ))}
        </div>
      </div>
      <div className={styles.subtotal}>
        <span>Subtotal</span>
        <strong>{dinero(subtotalDe(linea))}</strong>
      </div>
      {visible && (
        <p id={idProblema} className={styles.problema}>
          {problema}
        </p>
      )}
    </li>
  );
}
