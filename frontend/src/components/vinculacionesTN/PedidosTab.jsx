import { useEffect, useState } from 'react';
import { Eye } from 'lucide-react';
import { Pagination } from '../kit';
import EnvioGbp from './EnvioGbp';
import PedidoDetalle from './PedidoDetalle';
import { pedidosAPI } from './pedidosApi';
import {
  AREA,
  AREAS,
  COMPARACION,
  ESTADO_PAGO,
  ESTADO_SOMBRA,
  FILTROS,
  FORMA_PAGO,
  MOTIVO_REVISION,
  CAMPO,
  textoAccion,
} from './pedidosFormat';
import { formatEntero, formatFecha, formatPrecio, mensajeError } from './vinculacionesFormat';
import PhoneTable from '../kit/PhoneTable';
import styles from './Pedidos.module.css';

const PAGE_SIZES = [25, 50, 100, 200];

/** What is wrong or still open with the order, in a few lines. */
function Novedades({ pedido }) {
  const lineas = [
    ...pedido.review_reasons.map((motivo) => MOTIVO_REVISION[motivo] ?? motivo),
    ...pedido.unexplained.map((campo) => `Difiere: ${CAMPO[campo] ?? campo}`),
    ...pedido.would_actions.map(textoAccion),
  ];
  if (lineas.length === 0) return <span className={styles.secundario}>—</span>;
  return (
    <ul className={styles.lista}>
      {lineas.map((linea, indice) => (
        <li key={`${indice}-${linea}`}>{linea}</li>
      ))}
    </ul>
  );
}

function FilaPedido({ pedido, onVer }) {
  return (
    <tr>
      <td>
        <span className={styles.apilado}>
          <span className={styles.nombre}>#{pedido.number ?? '—'}</span>
          <span className={styles.secundario}>TN {pedido.tn_order_id}</span>
        </span>
      </td>
      <td>{formatFecha(pedido.tn_created_at)}</td>
      <td>
        <span className={styles.apilado}>
          <span>{ESTADO_PAGO[pedido.payment_status] ?? pedido.payment_status ?? '—'}</span>
          <span className={styles.secundario}>{FORMA_PAGO[pedido.payment_kind] ?? '—'}</span>
        </span>
      </td>
      <td className={styles.num}>{formatPrecio(pedido.total)}</td>
      <td>{pedido.target_ssos_id ? `${AREA[pedido.target_ssos_id]} (${pedido.target_ssos_id})` : '—'}</td>
      <td>
        <span className={styles.apilado}>
          <span className={`${styles.pill} ${styles[`pill_${pedido.comparison_status}`]}`}>
            {COMPARACION[pedido.comparison_status] ?? pedido.comparison_status}
          </span>
          <span className={styles.secundario}>{ESTADO_SOMBRA[pedido.state] ?? pedido.state}</span>
        </span>
      </td>
      <td>{pedido.gbp_soh_id ?? <span className={styles.secundario}>—</span>}</td>
      <td className={styles.novedades}>
        <Novedades pedido={pedido} />
      </td>
      <td className={styles.acciones}>
        <button
          type="button"
          className="btn-tesla outline sm"
          aria-label={`Ver el pedido ${pedido.number ?? pedido.tn_order_id}`}
          onClick={() => onVer(pedido)}
        >
          <Eye size={14} aria-hidden="true" /> Ver
        </button>
      </td>
    </tr>
  );
}

/** GBP's `st_id` per payment kind: the report the owner asked for ("hay que ver si hay otros"). */
function StPorFormaPago({ resumen }) {
  const filas = resumen.data?.st_id_by_payment_kind ?? [];
  return (
    <section className={styles.card} aria-label="st_id de GBP por forma de pago">
      <h2 className={styles.titulo}>Condición de pago (st_id) que usó GBP, por forma de pago</h2>
      {filas.length === 0 ? (
        <p className={styles.nota}>{resumen.error ? 'No se pudo cargar el resumen.' : 'Todavía no hay pedidos de GBP para comparar.'}</p>
      ) : (
        <PhoneTable>
          <table className={styles.tablaCampos} aria-label="st_id por forma de pago">
            <thead>
              <tr>
                <th scope="col">Forma de pago en Tienda Nube</th>
                <th scope="col">st_id de GBP</th>
                <th scope="col" className={styles.num}>
                  Pedidos
                </th>
              </tr>
            </thead>
            <tbody>
              {filas.map((fila) => (
                <tr key={`${fila.payment_kind}-${fila.gbp_st_id}`}>
                  <th scope="row">{FORMA_PAGO[fila.payment_kind] ?? fila.payment_kind}</th>
                  <td>{fila.gbp_st_id ?? '—'}</td>
                  <td className={styles.num}>{formatEntero(fila.orders)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </PhoneTable>
      )}
    </section>
  );
}

/**
 * "Pedidos" (tn-pedidos-sombra S6): for every TN order, the GBP order Pricing would send against the one GBP's own module
 * created. Read-only: nothing is sent to GBP or Tienda Nube. Filters with their counts, the area, one page of orders, each
 * order's field-by-field comparison and GBP's `st_id` per payment kind.
 *
 * @param {object} props
 * @param {number} props.version Reads the list again when it changes.
 * @param {{ data: object | null, error: boolean }} props.resumen `GET /pedidos/resumen`, loaded by the page.
 */
export default function PedidosTab({ version, resumen }) {
  const [filtro, setFiltro] = useState('diff');
  const [area, setArea] = useState('');
  const [offset, setOffset] = useState(0);
  const [pageSize, setPageSize] = useState(50);
  const [intento, setIntento] = useState(0);
  const [lectura, setLectura] = useState({ estado: 'cargando', filas: [], total: 0 });
  const [abierto, setAbierto] = useState(null);

  useEffect(() => {
    let activo = true;
    setLectura((prev) => ({ ...prev, estado: 'cargando' }));
    pedidosAPI
      .listar({
        status: filtro || undefined,
        area: area || undefined,
        page: Math.floor(offset / pageSize) + 1,
        page_size: pageSize,
      })
      .then(({ data }) => activo && setLectura({ estado: 'listo', filas: data.rows ?? [], total: data.total ?? 0 }))
      .catch((err) => activo && setLectura({ estado: 'error', filas: [], total: 0, mensaje: mensajeError(err, 'No se pudo cargar la lista.') }));
    return () => {
      activo = false;
    };
  }, [filtro, area, offset, pageSize, version, intento]);

  const elegirFiltro = (id) => {
    setFiltro((actual) => (actual === id ? '' : id));
    setOffset(0);
  };
  const cuenta = (id) => (resumen.data ? formatEntero(resumen.data.counts?.[id] ?? 0) : resumen.error ? '—' : '…');
  const { filas } = lectura;

  return (
    <>
      <p className={styles.explicacion}>
        Para cada pedido de Tienda Nube, el pedido que Pricing mandaría a GBP comparado con el que creó el módulo de GBP. La
        lista es una sombra: solo el envío a GBP de abajo, si está encendido, crea pedidos en GBP. Un pedido sin pago se arma en Área comercial (10) y el de GBP queda en 5:
        esa diferencia es esperada.
      </p>
      <EnvioGbp />
      <section className={styles.filtros} aria-label="Filtros de pedidos">
        <div className={styles.chips} role="group" aria-label="Filtrar pedidos">
          {FILTROS.map(({ id, etiqueta }) => (
            <button
              key={id}
              type="button"
              className={`${styles.chip} ${filtro === id ? styles.chipActivo : ''}`}
              aria-pressed={filtro === id}
              onClick={() => elegirFiltro(id)}
            >
              {etiqueta} · {cuenta(id)}
            </button>
          ))}
        </div>
        <label className={styles.campo}>
          <span className={styles.label}>Área</span>
          <select
            className={styles.select}
            value={area}
            onChange={(e) => {
              setArea(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">Todas</option>
            {AREAS.map(({ id, etiqueta }) => (
              <option key={id} value={id}>
                {etiqueta}
              </option>
            ))}
          </select>
        </label>
      </section>

      <section className={styles.card}>
        {lectura.estado === 'error' ? (
          <div className={styles.error} role="alert">
            <span>{lectura.mensaje}</span>
            <button type="button" className="btn-tesla outline sm" onClick={() => setIntento((n) => n + 1)}>
              Reintentar
            </button>
          </div>
        ) : lectura.estado === 'cargando' && filas.length === 0 ? (
          <p className={styles.nota} role="status">
            Cargando pedidos…
          </p>
        ) : filas.length === 0 ? (
          <p className={styles.nota}>No hay pedidos con ese filtro.</p>
        ) : (
          <PhoneTable className={styles.scroller}>
            <table className={styles.table} aria-label="Pedidos">
              <thead>
                <tr>
                  <th scope="col">Pedido</th>
                  <th scope="col">Fecha</th>
                  <th scope="col">Pago</th>
                  <th scope="col" className={styles.num}>
                    Total
                  </th>
                  <th scope="col">Área</th>
                  <th scope="col">Comparación</th>
                  <th scope="col">Pedido de GBP</th>
                  <th scope="col">Novedades</th>
                  <th scope="col" className={styles.acciones}>
                    <span className={styles.srOnly}>Acciones</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {filas.map((pedido) => (
                  <FilaPedido key={pedido.tn_order_id} pedido={pedido} onVer={setAbierto} />
                ))}
              </tbody>
            </table>
          </PhoneTable>
        )}
        {lectura.total > 0 && (
          <Pagination
            total={lectura.total}
            offset={offset}
            pageSize={pageSize}
            pageSizeOptions={PAGE_SIZES}
            onOffsetChange={setOffset}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setOffset(0);
            }}
            summary={
              <span>
                mostrando {offset + 1}-{Math.min(offset + pageSize, lectura.total)} de {lectura.total.toLocaleString('es-AR')}{' '}
                pedidos
              </span>
            }
          />
        )}
      </section>

      <StPorFormaPago resumen={resumen} />
      {abierto && <PedidoDetalle pedido={abierto} onClose={() => setAbierto(null)} />}
    </>
  );
}
