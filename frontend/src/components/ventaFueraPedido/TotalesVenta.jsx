import { useState } from 'react';
import { Undo2 } from 'lucide-react';
import { dinero } from '../ventasFueraPdf/formato';
import { CON_IVA, MARKUP, SIN_IVA, aValor, comoTexto, ejemploDe, porcentaje } from '../../utils/ventaFueraPedido';
import styles from './TotalesVenta.module.css';

const NOMBRES = {
  [CON_IVA]: 'Total del pedido con IVA',
  [SIN_IVA]: 'Total del pedido sin IVA',
  [MARKUP]: 'Markup del pedido, %',
};
const EXPLICACION = {
  [MARKUP]: 'Pone el mismo markup en todas las líneas que no están fijas.',
  importe: 'Se reparte entre las líneas que no están fijas, en proporción a lo que vale cada una.',
};

/** The price or markup of the whole order, typed in the way chosen for the screen. Nothing changes until it is applied. */
function DelPedido({ vista, calculo, puedeDeshacer, onAplicar, onDeshacer }) {
  const [texto, setTexto] = useState('');
  const [error, setError] = useState(null);
  const actual = { [CON_IVA]: calculo?.total, [SIN_IVA]: calculo?.neto, [MARKUP]: calculo?.markup }[vista];

  const aplicar = async () => {
    const valor = aValor(vista, texto);
    if (valor === null) {
      setError(ejemploDe(vista));
      return;
    }
    const problema = await onAplicar({ modo: vista, valor });
    setError(problema);
    if (!problema) setTexto('');
  };

  return (
    <div className={styles.pedido}>
      <label htmlFor="venta-precio-pedido">{NOMBRES[vista]}</label>
      <div className={styles.controles}>
        <input
          id="venta-precio-pedido"
          className={styles.precio}
          inputMode={vista === MARKUP ? 'text' : 'decimal'}
          placeholder={comoTexto(vista, actual)}
          value={texto}
          aria-invalid={error ? true : undefined}
          aria-describedby="venta-precio-pedido-nota"
          onChange={(e) => {
            setTexto(e.target.value);
            setError(null);
          }}
          onKeyDown={(e) => e.key === 'Enter' && aplicar()}
        />
        <button type="button" className="btn-tesla outline-subtle-primary" onClick={aplicar}>
          Aplicar al pedido
        </button>
        {puedeDeshacer && (
          <button type="button" className="btn-tesla ghost" onClick={onDeshacer}>
            <Undo2 size={16} aria-hidden="true" /> Deshacer
          </button>
        )}
      </div>
      <p
        id="venta-precio-pedido-nota"
        role={error ? 'alert' : undefined}
        className={error ? styles.problema : styles.nota}
      >
        {error ?? EXPLICACION[vista] ?? EXPLICACION.importe}
      </p>
    </div>
  );
}

/** The figures of the invoice, and the price of the whole order. `alDia`: they are of what is on screen now. */
export default function TotalesVenta({ calculo, alDia, incompletas, verMarkup, ...pedido }) {
  const { neto = null, iva = [], total = null, markup = null, sin_costo: sinCosto = [] } = calculo ?? {};
  return (
    <div className={styles.contenedor}>
      {/* Another way of typing it: what was half typed is not read as if it were in the new one. */}
      <DelPedido key={pedido.vista} calculo={calculo} {...pedido} />
      <dl className={`${styles.totales} ${alDia ? '' : styles.calculando}`} aria-busy={!alDia}>
        <div>
          <dt>Neto</dt>
          <dd>{dinero(neto)}</dd>
        </div>
        {iva.map(({ tasa, importe }) => (
          <div key={tasa}>
            <dt>IVA {porcentaje(tasa)}</dt>
            <dd>{dinero(importe)}</dd>
          </div>
        ))}
        <div className={styles.total}>
          <dt>Total</dt>
          <dd>{dinero(total)}</dd>
        </div>
        {verMarkup && (
          <div>
            <dt>Markup del pedido</dt>
            <dd>{porcentaje(markup)}</dd>
          </div>
        )}
        {verMarkup && sinCosto.length > 0 && (
          <div className={styles.aviso}>
            <dt>El markup no cuenta lo que no tiene costo: {sinCosto.join(', ')}.</dt>
          </div>
        )}
        {incompletas > 0 && (
          <div className={styles.aviso}>
            <dt>
              Falta completar {incompletas === 1 ? '1 línea: no está' : `${incompletas} líneas: no están`} en el total.
            </dt>
          </div>
        )}
      </dl>
    </div>
  );
}
