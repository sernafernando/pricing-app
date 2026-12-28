import { useCallback, useEffect, useState } from 'react';
import page from '../../pages/VentaFueraPedidos.module.css';
import api from '../../services/api';
import serials from '../serials/Serials.module.css';
import { units } from '../serials/format';
import { mensajeError } from '../ventasFueraPdf/formato';

/** The sales with units to scan before their invoice, the oldest first. */
export default function WaitingSales({ onPick }) {
  const [{ data, error }, setAnswer] = useState({ data: null, error: null });
  const read = useCallback(
    () =>
      api.get('/sale-units').then(
        (answer) => setAnswer({ data: answer.data, error: null }),
        (err) => setAnswer({ data: null, error: mensajeError(err, 'No se pudieron leer las ventas. Probá de nuevo.') }),
      ),
    [],
  );
  useEffect(() => {
    read();
  }, [read]);

  return (
    <section className={page.tarjeta}>
      <h2>Ventas para pistolear</h2>
      {error && (
        <p role="alert" className={serials.error}>
          {error} <button type="button" className="btn-tesla ghost sm" onClick={read}>Reintentar</button>
        </p>
      )}
      {!data && !error && <p className={page.nota}>Cargando…</p>}
      {data && !data.enabled && <p className={page.nota}>El pistoleo de las ventas todavía no está encendido.</p>}
      {data?.enabled && data.sales.length === 0 && <p className={page.nota}>No hay ventas esperando.</p>}
      <ul className={serials.purchases}>
        {data?.sales.map((sale) => {
          const left = sale.needed - sale.done;
          return (
            <li key={sale.id}>
              <span>
                <strong>Venta N° {sale.id}, {sale.customer || 'Sin nombre'}</strong>
                <small>
                  {left === 1 ? 'Falta' : 'Faltan'} {left} de {units(sale.needed, 'unidad', 'unidades')}: {sale.missing}
                </small>
              </span>
              <button type="button" className="btn-tesla outline-subtle-primary sm" aria-label={`Pistolear la venta ${sale.id}`} onClick={() => onPick(sale.id)}>
                Pistolear
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
