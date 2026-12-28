import { Search } from 'lucide-react';
import useIsPhone from '../../hooks/useIsPhone';
import DateRangeFilter from '../DateRangeFilter';
import { FacetChips, Pagination, StatusPill, SwitchChip, TableShell } from '../kit';
import PageFilters from '../kit/PageFilters';
import InvoiceBadge from '../saleInvoices/InvoiceBadge';
import { stateOf } from '../shipments/shipmentState';
import { dinero, fechaHora } from '../ventasFueraPdf/formato';
import { SALE_STATES, STATE_HINTS, STATE_KEYS, STATE_LABELS } from './saleState';
import styles from './SalesList.module.css';

const PAGE_SIZES = [50, 100, 200];
const NO_DATES = { desde: '', hasta: '', filtro: null };

const nameOfCustomer = (sale) => sale.cliente.nombre || 'Sin nombre';
const documentOf = ({ cliente }) => [cliente.documento_tipo, cliente.documento].filter(Boolean).join(' ');
const dateOf = (sale) => fechaHora(sale.creado_el).split(' ')[0];

function Invoice({ sale }) {
  if (sale.state === 'invoiced') return <InvoiceBadge invoice={sale.factura} />;
  const { text, tone } = SALE_STATES[sale.state];
  return (
    <StatusPill tone={tone} variant="soft">
      {text}
    </StatusPill>
  );
}

function Shipment({ shipment, named = false }) {
  if (!shipment) return <span className={styles.none}>Sin envío</span>;
  const { text, tone } = stateOf(shipment);
  return (
    <span className={styles.shipment}>
      <StatusPill tone={tone} variant="soft">
        {named ? `Envío: ${text.toLowerCase()}` : text}
      </StatusPill>
      {shipment.count > 1 && <span className={styles.none}>{shipment.count} envíos</span>}
    </span>
  );
}

const columnsOf = (withShipments, onOpen, busy) =>
  [
    {
      key: 'id',
      header: 'N°',
      width: 80,
      render: (s) => (
        <button
          type="button"
          className={styles.open}
          aria-label={`Abrir la venta ${s.id} de ${nameOfCustomer(s)}`}
          disabled={busy}
          onClick={() => onOpen(s.id)}
        >
          {s.id}
        </button>
      ),
    },
    { key: 'date', header: 'Fecha', width: 110, render: dateOf },
    {
      key: 'customer',
      header: 'Cliente',
      width: 320,
      fill: true,
      render: (s) => (
        <span className={styles.customer}>
          <span>{nameOfCustomer(s)}</span>
          <span className={styles.none}>{documentOf(s)}</span>
        </span>
      ),
    },
    { key: 'seller', header: 'Vendedor', width: 150, render: (s) => s.vendedor?.nombre ?? '—' },
    { key: 'invoice', header: 'Factura', width: 270, render: (s) => <Invoice sale={s} /> },
    withShipments && {
      key: 'shipment',
      header: 'Envío',
      width: 150,
      render: (s) => <Shipment shipment={s.shipment} />,
    },
    {
      key: 'total',
      header: 'Total',
      width: 170,
      align: 'right',
      render: (s) => <strong className={styles.amount}>{dinero(s.total)}</strong>,
    },
  ].filter(Boolean);

function Cards({ sales, withShipments, busy, onOpen }) {
  return (
    <ul className={styles.cards}>
      {sales.map((s) => (
        <li key={s.id}>
          <button
            type="button"
            aria-label={`Abrir la venta ${s.id} de ${nameOfCustomer(s)}`}
            disabled={busy}
            onClick={() => onOpen(s.id)}
          >
            <span className={styles.line}>
              <strong>{nameOfCustomer(s)}</strong>
              <strong className={styles.amount}>{dinero(s.total)}</strong>
            </span>
            <span className={styles.none}>
              {[`N° ${s.id}`, dateOf(s), s.vendedor?.nombre].filter(Boolean).join(' · ')}
            </span>
            <span className={styles.marks}>
              <Invoice sale={s} />
              {withShipments && <Shipment shipment={s.shipment} named />}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/**
 * The sales loaded in Pricing, from the draft on (odoo-roadmap G).
 *
 * @param {object} props
 * @param {ReturnType<typeof import('../../hooks/useSalesList').default>} props.list
 * @param {boolean} props.busy One is being opened: no other one is.
 * @param {(id: number) => void} props.onOpen
 */
export default function SalesList({ list, busy, onOpen }) {
  const phone = useIsPhone();
  const { data, error, loading, filters, change, clear, read } = list;
  const { text, state, noShipment, seller, range, offset, pageSize } = filters;
  const filtered = Boolean(text.trim() || state || noShipment || seller || range.desde);
  const sales = data?.pedidos ?? [];
  const withShipments = data?.with_shipments ?? false;

  return (
    <>
      <section className={styles.filters} aria-label="Filtros">
        <div className={styles.row}>
          <div className={styles.search}>
            <Search size={16} aria-hidden="true" />
            <input
              type="search"
              className={styles.field}
              aria-label="Buscar"
              placeholder="Cliente, CUIT, N° de venta o de factura"
              maxLength={100}
              value={text}
              onChange={(e) => change({ text: e.target.value })}
            />
          </div>
          <PageFilters count={(seller ? 1 : 0) + (range.desde ? 1 : 0)} done={data?.total === 1 ? 'Ver 1 venta' : `Ver ${data?.total ?? 0} ventas`}>
            <DateRangeFilter
              fechaDesde={range.desde}
              fechaHasta={range.hasta}
              filtroActivo={range.filtro}
              onChange={(chosen) => change({ range: chosen })}
            />
            {range.desde && (
              <button type="button" className="btn-tesla ghost sm" onClick={() => change({ range: NO_DATES })}>
                Todas las fechas
              </button>
            )}
            {data?.sellers.length > 0 && (
              <select
                className={styles.select}
                aria-label="Vendedor"
                value={seller}
                onChange={(e) => change({ seller: e.target.value })}
              >
                <option value="">Todos los vendedores</option>
                {data.sellers.map((s) => (
                  <option key={s.sm_id} value={s.sm_id}>
                    {s.nombre}
                  </option>
                ))}
              </select>
            )}
          </PageFilters>
        </div>
        <div className={styles.row}>
          <FacetChips
            label="Estado"
            options={STATE_KEYS}
            labels={STATE_LABELS}
            hints={STATE_HINTS}
            counts={data?.counts}
            total={data && Object.values(data.counts).reduce((sum, n) => sum + n, 0)}
            activeValue={state}
            onChange={(chosen) => change({ state: chosen })}
          />
          {withShipments && (
            <SwitchChip
              label="Sin envío"
              title="No tienen un envío en curso"
              checked={noShipment}
              onChange={(on) => change({ noShipment: on })}
            />
          )}
        </div>
      </section>

      {error && (
        <div role="alert" className={styles.error}>
          {error}{' '}
          <button type="button" className="btn-tesla ghost sm" onClick={read}>
            Reintentar
          </button>
        </div>
      )}

      {(data || !error) && (
        <section className={styles.list} aria-label="Ventas" aria-busy={loading}>
          {!data && <p className={styles.empty}>Cargando…</p>}
          {data && data.total === 0 && (
            <div className={styles.empty}>
              {filtered ? (
                <>
                  No hay ventas con estos filtros.{' '}
                  <button type="button" className="btn-tesla ghost sm" onClick={clear}>
                    Quitar los filtros
                  </button>
                </>
              ) : (
                'Todavía no hay ventas cargadas. Tocá Nueva venta para cargar la primera.'
              )}
            </div>
          )}
          {sales.length > 0 &&
            (phone ? (
              <Cards sales={sales} withShipments={withShipments} busy={busy} onOpen={onOpen} />
            ) : (
              <TableShell
                columns={columnsOf(withShipments, onOpen, busy)}
                rows={sales}
                getRowKey={(s) => s.id}
                onRowClick={(s) => !busy && onOpen(s.id)}
                ariaLabel="Ventas"
              />
            ))}
          {data?.total > 0 && (
            <div className={styles.pages}>
              <Pagination
                total={data.total}
                offset={offset}
                pageSize={pageSize}
                onOffsetChange={(next) => change({ offset: next })}
                onPageSizeChange={(size) => change({ pageSize: size })}
                pageSizeOptions={PAGE_SIZES}
              />
            </div>
          )}
        </section>
      )}
    </>
  );
}
