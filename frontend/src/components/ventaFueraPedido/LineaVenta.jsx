import { Lock, LockOpen, Trash2 } from 'lucide-react';
import { dinero } from '../ventasFueraPdf/formato';
import {
  CON_IVA,
  MARKUP,
  SIN_IVA,
  VISTAS,
  cantidadNueva,
  comoTexto,
  porcentaje,
  precioEscrito,
  problemaDe,
} from '../../utils/ventaFueraPedido';
import StatusPill from '../kit/StatusPill';
import AvisoOdoo from './AvisoOdoo';
import styles from './LineaVenta.module.css';

const LISTAS = [
  { campo: 'gremio', nombre: 'Gremio' },
  { campo: 'sugerido', nombre: 'Sugerido' },
];

/** One of Tienda's prices in the way chosen: what the button says and what it puts. A markup is only shown: the price
 * it puts is the exact one. */
function precioDeLista(producto, campo, vista) {
  const [sinIva, conIva] = [producto[`precio_${campo}`], producto[`precio_${campo}_con_iva`]];
  if (vista === CON_IVA) return { texto: dinero(conIva), modo: CON_IVA, valor: conIva };
  if (vista === SIN_IVA) return { texto: dinero(sinIva), modo: SIN_IVA, valor: sinIva };
  const markup = producto[`markup_${campo}`] ?? null;
  return { texto: markup === null ? dinero(sinIva) : porcentaje(markup), modo: SIN_IVA, valor: sinIva };
}

/**
 * One product of the sale. No price is put by default: one of Tienda's is tapped, or it is typed in the way chosen for
 * the screen (`vista`); the others are shown. `avisoOdoo`: it is not in Odoo yet. `calculada`: its figures from the server, null while they are coming.
 * `children`: what goes below it.
 */
export default function LineaVenta({ linea, avisoOdoo, vista, verMarkup, calculada, mostrarProblema, onCambiar, onQuitar, children }) {
  const { producto } = linea;
  const nombre = producto.descripcion || producto.codigo;
  const actual = VISTAS.find((v) => v.value === vista);
  const propio = linea.modo === vista;
  const valor = propio ? linea.texto : comoTexto(vista, calculada?.[actual.campo]);
  const sinMarkup = vista === MARKUP && calculada?.motivo_markup;
  const problema = problemaDe(linea);
  const visible = problema && (mostrarProblema || producto.motivo || linea.texto.trim() !== '');
  const idProblema = `linea-${linea.clave}-problema`;
  const invalida = { 'aria-invalid': visible ? true : undefined, 'aria-describedby': visible ? idProblema : undefined };
  const hayPrecio = calculada && calculada.precio_neto !== null;
  const conIva = vista === CON_IVA;

  return (
    <li className={styles.linea}>
      <div className={styles.producto}>
        <span className={styles.nombre}>{nombre}</span>
        <span className={styles.codigo}>
          {producto.codigo} · IVA {porcentaje(producto.iva)}
        </span>
        {producto.trial && (
          <span>
            <StatusPill tone="warning" variant="soft">
              Producto de prueba
            </StatusPill>
          </span>
        )}
        <AvisoOdoo aviso={avisoOdoo} />
      </div>
      <div className={styles.botones}>
        <button
          type="button"
          className={`btn-tesla ghost sm icon-only ${linea.fijo ? styles.fijo : ''}`}
          aria-label={`Fijar el precio de ${nombre}`}
          aria-pressed={linea.fijo}
          title={
            linea.fijo ? 'Precio fijo: el precio del pedido no lo cambia' : 'Fijar: que el precio del pedido no lo cambie'
          }
          onClick={() => onCambiar({ fijo: !linea.fijo })}
        >
          {linea.fijo ? <Lock size={16} aria-hidden="true" /> : <LockOpen size={16} aria-hidden="true" />}
        </button>
        <button
          type="button"
          className="btn-tesla ghost sm icon-only"
          aria-label={`Quitar ${nombre}`}
          title="Quitar"
          onClick={onQuitar}
        >
          <Trash2 size={16} aria-hidden="true" />
        </button>
      </div>
      <label className={styles.campo}>
        <span>Cantidad</span>
        <input
          className={styles.cantidad}
          inputMode="numeric"
          aria-label={`Cantidad de ${nombre}`}
          value={linea.cantidad}
          onChange={(e) => onCambiar(cantidadNueva(linea, e.target.value))}
        />
      </label>
      <div className={styles.campo}>
        <label htmlFor={`linea-${linea.clave}-precio`}>{actual.nombre}</label>
        <div className={styles.precios}>
          <input
            id={`linea-${linea.clave}-precio`}
            className={styles.precio}
            // A phone's decimal keyboard may have no minus, and a markup can be negative.
            inputMode={vista === MARKUP ? 'text' : 'decimal'}
            aria-label={`${actual.nombre} de ${nombre}`}
            value={valor}
            disabled={Boolean(sinMarkup)}
            onChange={(e) => onCambiar(precioEscrito(vista, e.target.value))}
            {...invalida}
          />
          {LISTAS.map(({ campo, nombre: lista }) => {
            const precio = precioDeLista(producto, campo, vista);
            const falta = precio.valor === null;
            return (
              <button
                key={campo}
                type="button"
                className="btn-tesla outline-subtle-primary sm"
                disabled={falta}
                title={falta ? `No tiene precio ${lista}` : `Usar el precio ${lista} de Tienda`}
                aria-label={`Usar ${lista} en ${nombre}`}
                onClick={() => onCambiar(precioEscrito(precio.modo, comoTexto(precio.modo, precio.valor)))}
              >
                {lista} {precio.texto}
              </button>
            );
          })}
        </div>
        {sinMarkup && <span className={styles.aviso}>{calculada.motivo_markup}.</span>}
        {/* Always there: the lines do not jump while the figures are coming. */}
        <span className={styles.otros}>
          {hayPrecio &&
            [
              !conIva && `Con IVA ${dinero(calculada.precio_con_iva)}`,
              vista !== SIN_IVA && `Sin IVA ${dinero(calculada.precio_neto)}`,
              verMarkup && vista !== MARKUP && `Markup ${porcentaje(calculada.markup)}`,
            ]
              .filter(Boolean)
              .join(' · ')}
        </span>
        {calculada?.bajo_costo && <span className={styles.aviso}>Está por debajo del costo.</span>}
      </div>
      <div className={styles.subtotal}>
        <span>Subtotal {conIva ? 'con IVA' : 'sin IVA'}</span>
        <strong>{dinero((conIva ? calculada?.subtotal_con_iva : calculada?.subtotal) ?? null)}</strong>
      </div>
      {visible && (
        <p id={idProblema} className={styles.problema}>
          {problema}
        </p>
      )}
      {children}
    </li>
  );
}
