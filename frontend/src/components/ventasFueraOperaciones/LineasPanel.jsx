import { Check, Package, Pencil, Undo2, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { StatusPill, TableShell } from '../kit';
import { formatPct } from '../kit/kpiFormat';
import { comprobante, dinero, entero, fecha } from '../ventasFueraPdf/formato';
import { CAUSAS_SIN_PRODUCTO, mlReinvoiceOf, ORIGEN_PRODUCTO, tituloCosto, VIAS_ENVIO } from '../../utils/ventasFueraOperaciones';
import SellOutCelda from './SellOutCelda';
import styles from './LineasPanel.module.css';

const enRevision = (linea) => linea.override_estado === 'revisar' || linea.override?.estado === 'revisar';
const conCorreccion = (linea) => Boolean(linea.override);
// A fix holding a manual cost: changing (saving re-applies the cost), removing or confirming it changes the sale's
// cost (ventas.editar_costo).
const conCostoManual = (linea) => linea.override?.costo_unitario != null;

function Articulo({ linea, children }) {
  const causa = CAUSAS_SIN_PRODUCTO[linea.sin_producto_causa];
  const origen = ORIGEN_PRODUCTO[linea.item_origen];
  return (
    <div className={styles.articulo}>
      <span className={styles.nombre}>{linea.producto || linea.articulo}</span>
      {linea.producto && <span className={styles.suave}>{linea.articulo}</span>}
      <div className={styles.flags}>
        {linea.sin_producto && (
          <StatusPill tone="warning" title={causa}>
            Sin producto
          </StatusPill>
        )}
        {conCorreccion(linea) && !enRevision(linea) && (
          <StatusPill tone="info" title={linea.override.usuario ? `Corregido por ${linea.override.usuario}` : undefined}>
            Manual
          </StatusPill>
        )}
        {enRevision(linea) && (
          <StatusPill tone="danger" title="La línea cambió en una carga nueva: la corrección no se aplicó">
            Revisar
          </StatusPill>
        )}
      </div>
      {linea.sin_producto && causa && <span className={styles.causa}>{causa}</span>}
      {!linea.sin_producto && origen && <span className={styles.suave}>{origen}</span>}
      {(linea.envios_reales || []).map((envio) => (
        <span key={envio.shipping_id} className={styles.suave}>
          {`Costo real del envío ${envio.shipping_id} del ${fecha(envio.fecha_envio)}. ${VIAS_ENVIO[envio.via]}`}
        </span>
      ))}
      {children}
    </div>
  );
}

/** The row of a shipment the document does not charge: which one it is and how it was tied. */
function GastosDeEnvio({ linea }) {
  const { shipping_id: shippingId, fecha_envio: fechaEnvio, via } = linea.envio_vinculado;
  return (
    <div className={styles.articulo}>
      <span className={styles.nombre}>{linea.articulo}</span>
      <span className={styles.suave}>{`Envío ${shippingId} del ${fecha(fechaEnvio)}`}</span>
      <span className={styles.suave}>{`${VIAS_ENVIO[via]}. ${via === 'venta' ? 'Lo pagamos nosotros' : 'No está cobrado en el comprobante'}`}</span>
    </div>
  );
}

/** A shipment that may be this sale's (same customer, near date): counted only once somebody says so. */
function EnvioPorConfirmar({ envio, veCosto, puedeConfirmar, ocupado, onEnvio }) {
  return (
    <section className={styles.envio} aria-label="Envío por confirmar">
      <p className={styles.envioTexto}>
        <strong>¿Este envío es de esta venta?</strong>
        <span>
          {`Envío ${envio.shipping_id} del ${fecha(envio.fecha_envio)}`}
          {veCosto && (envio.costo == null ? ' · todavía sin costo' : ` · ${dinero(envio.costo)}`)}
        </span>
        <span className={styles.suave}>Es del mismo cliente y de una fecha cercana. Hasta que lo confirmes, no se cuenta.</span>
      </p>
      {puedeConfirmar && (
        <div className={styles.acciones}>
          <button type="button" className={styles.accion} onClick={() => onEnvio(envio, 'confirmar')} disabled={ocupado}>
            <Check size={13} aria-hidden="true" />
            Sí, es de esta venta
          </button>
          <button type="button" className={styles.accion} onClick={() => onEnvio(envio, 'rechazar')} disabled={ocupado}>
            <X size={13} aria-hidden="true" />
            No es de esta venta
          </button>
        </div>
      )}
    </section>
  );
}

function Acciones({ linea, veCosto, puedeEditarCosto, onCosto, onProducto, onQuitar, onConfirmar, ocupado }) {
  const n = linea.renglon;
  // Without ventas_fuera.ver_costo a fix's manual cost comes blank: whether it holds one is unknown, so it is not
  // touched (the API would refuse it).
  const costoOculto = !veCosto && linea.override != null;
  const tocaCosto = puedeEditarCosto || (!costoOculto && !conCostoManual(linea));
  return (
    <div className={styles.acciones}>
      {puedeEditarCosto && (
        <button type="button" className={styles.accion} onClick={() => onCosto(linea)} aria-label={`Editar costo de la línea ${n}`} disabled={ocupado}>
          <Pencil size={13} aria-hidden="true" />
          Costo
        </button>
      )}
      {tocaCosto && (
        <button type="button" className={styles.accion} onClick={() => onProducto(linea)} aria-label={`Asignar producto de la línea ${n}`} disabled={ocupado}>
          <Package size={13} aria-hidden="true" />
          Producto
        </button>
      )}
      {enRevision(linea) && tocaCosto && (
        <button type="button" className={styles.accion} onClick={() => onConfirmar(linea)} aria-label={`Confirmar corrección de la línea ${n}`} disabled={ocupado}>
          <Check size={13} aria-hidden="true" />
          Confirmar
        </button>
      )}
      {conCorreccion(linea) && tocaCosto && (
        <button type="button" className={styles.accion} onClick={() => onQuitar(linea)} aria-label={`Quitar corrección de la línea ${n}`} disabled={ocupado}>
          <Undo2 size={13} aria-hidden="true" />
          Quitar corrección
        </button>
      )}
    </div>
  );
}

/**
 * The lines of one PDF document (drill-down of Operaciones por Fuera): product or article with its flags (Sin
 * producto and why, Manual, Revisar), quantities and money, and with `puedeCorregir` the fixes of each line. A manual
 * cost (typing it, or removing / confirming a fix that holds one) also needs `puedeEditarCosto`
 * (ventas.editar_costo).
 */
export default function LineasPanel({
  operacion,
  figuras = { costo: true, ganancia: true, markup: true },
  costoLabel,
  puedeCorregir,
  puedeEditarCosto = false,
  error,
  ocupado,
  onClose,
  onCosto,
  onProducto,
  onQuitar,
  onConfirmar,
  onEnvio,
}) {
  const reinvoice = mlReinvoiceOf(operacion);
  const columns = [
    { key: 'renglon', fit: true, header: '#', width: 40, align: 'right', render: (l) => l.renglon ?? '—' },
    {
      key: 'articulo',
      header: 'Artículo',
      width: 220,
      fill: true,
      // The fixes sit under the article, not in a last column: in the narrow panel that column scrolled out of view.
      render: (l) =>
        l.envio_vinculado ? (
          <GastosDeEnvio linea={l} />
        ) : (
          <Articulo linea={l}>
            {puedeCorregir && (
              <Acciones linea={l} veCosto={figuras.costo} puedeEditarCosto={puedeEditarCosto} onCosto={onCosto} onProducto={onProducto} onQuitar={onQuitar} onConfirmar={onConfirmar} ocupado={ocupado} />
            )}
          </Articulo>
        ),
    },
    { key: 'cantidad', fit: true, header: 'Cant.', width: 60, align: 'right', render: (l) => entero(l.cantidad) },
    { key: 'precio', fit: true, header: 'Precio', width: 120, align: 'right', render: (l) => dinero(l.precio) },
    ...(figuras.costo
      ? [
          {
            key: 'costo',
            fit: true,
            header: costoLabel,
            width: 120,
            align: 'right',
            render: (l) => (
              <span title={tituloCosto(l, dinero)}>
                {dinero(l.costo)}
              </span>
            ),
          },
        ]
      : []),
    ...(figuras.ganancia ? [{ key: 'total_gauss', fit: true, header: 'Total Gauss', width: 120, align: 'right', render: (l) => dinero(l.total_gauss) }] : []),
    ...(figuras.markup ? [{ key: 'markup', fit: true, header: 'Markup', width: 80, align: 'right', render: (l) => formatPct(l.markup) }] : []),
    // sell-out-ventas-fuera: the sell out credited to the line and the figures with it, as Métricas names them.
    ...(figuras.ganancia
      ? [
          { key: 'sell_out', fit: true, header: 'Sell out', width: 120, align: 'right', render: (l) => <SellOutCelda registro={l} /> },
          { key: 'total_gauss_sell', fit: true, header: 'Total c/ SO', width: 120, align: 'right', render: (l) => dinero(l.total_gauss_sell) },
        ]
      : []),
    ...(figuras.markup ? [{ key: 'markup_sell', fit: true, header: 'Markup c/ SO', width: 90, align: 'right', render: (l) => formatPct(l.markup_sell) }] : []),
  ];

  return (
    <div className={styles.panel}>
      <header className={styles.header}>
        <div className={styles.titulos}>
          <h2 className={styles.titulo}>{comprobante(operacion)}</h2>
          <p className={styles.sub}>
            {fecha(operacion.fecha)} · {operacion.cliente} · {operacion.empresa} · {operacion.vendedor}
          </p>
          <p className={styles.sub}>
            {operacion.condicion_venta}
            {operacion.cheque && Number(operacion.recargo_financiero) ? ` · Recargo financiero ${dinero(operacion.recargo_financiero)}` : ''}
          </p>
          {operacion.sale_id && (
            <Link className={styles.venta} to={`/ventas-fuera-pedidos?venta=${operacion.sale_id}`}>
              {`Ver el pedido N° ${operacion.sale_id}`}
            </Link>
          )}
        </div>
        <button type="button" className={styles.cerrar} onClick={onClose} aria-label="Cerrar líneas">
          <X size={16} aria-hidden="true" />
        </button>
      </header>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      {operacion.possible_double && (
        <section className={styles.envio} aria-label="Posible doble">
          <p className={styles.envioTexto}>
            <strong>{`¿Es la misma venta que ${operacion.possible_double}?`}</strong>
            <span>Tienen el mismo cliente, la misma fecha y el mismo importe, y hoy cuentan las dos.</span>
            <span className={styles.suave}>Si es la misma, hay que hacer la nota de crédito de una. Nada se quita solo.</span>
          </p>
        </section>
      )}
      {reinvoice && (
        <section className={styles.envio} aria-label="Refactura de Mercado Libre">
          <p className={styles.envioTexto}>
            <strong>{reinvoice.title}</strong>
            <span>{reinvoice.detail}</span>
          </p>
        </section>
      )}
      {operacion.envio_por_confirmar && (
        <EnvioPorConfirmar
          envio={operacion.envio_por_confirmar}
          veCosto={figuras.costo}
          puedeConfirmar={puedeCorregir && puedeEditarCosto}
          ocupado={ocupado}
          onEnvio={onEnvio}
        />
      )}
      <TableShell
        columns={columns}
        rows={operacion.lineas || []}
        getRowKey={(l) => l.id}
        ariaLabel="Líneas"
        emptyMessage="El comprobante no tiene líneas"
      />
    </div>
  );
}
