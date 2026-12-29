import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Ban, Check, ChevronLeft, ChevronRight, Clock, Eye, Inbox, Landmark, Pencil, Plus, RotateCcw, Send, Trash2, X } from 'lucide-react';
import { usePermisos } from '../../contexts/PermisosContext';
import { useDebounce } from '../../hooks/useDebounce';
import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import SearchInput from '../SearchInput';
import DataTable from '../compras/_shared/DataTable';
import ModalConfirmarEliminacion from '../compras/ModalConfirmarEliminacion';
import { ejeProcesalLabel } from '../compras/_shared/ejeProcesalLabel';
import EstadoBadge from '../compras/_shared/EstadoBadge';
import FiltersBar from '../compras/_shared/FiltersBar';
import LoadingBlock from '../compras/_shared/LoadingBlock';
import { equivalenteEnArs, formatMoneda } from '../compras/_shared/formatMoneda';
import styles from '../compras/TabPedidosCompra.module.css';
import OnAccountDialog from './OnAccountDialog';
import OrderDetail from './OrderDetail';
import OrderForm from './OrderForm';
import ReasonDialog from './ReasonDialog';
import SlowApproval from './SlowApproval';
import { day, whyNotSent, URL } from './orderFields';
import { postStep } from './postStep';

const PAGE_SIZE = 50;
const STATES = [
  { id: 'borrador', name: 'Borrador' },
  { id: 'pendiente_aprobacion', name: 'Sin aprobar' },
  { id: 'aprobado', name: 'Aprobado' },
  { id: 'en_cuenta_corriente', name: 'Cuenta corriente' },
  { id: 'rechazado', name: 'Rechazado' },
  { id: 'cancelado', name: 'Cancelado' },
];
const NO_FILTERS = { status: '', company_id: '', supplier_id: '', date_from: '', date_to: '', number: '', product: '', invoice: '', created_by_id: '' };
const NO_OPTIONS = { companies: [], suppliers: [], warehouses: [], creators: [] };
const COLUMNS = [
  { key: 'number', label: 'Número', width: '150px' },
  { key: 'company', label: 'Empresa', width: '110px' },
  { key: 'supplier', label: 'Proveedor' },
  { key: 'currency', label: 'Mon.', align: 'center', width: '60px' },
  { key: 'total', label: 'Monto', align: 'right', width: '150px' },
  { key: 'terms', label: 'Plazo', width: '100px' },
  { key: 'date', label: 'Fecha pago', width: '125px' },
  { key: 'status', label: 'Estado', width: '165px' },
  { key: 'process', label: 'Proceso', width: '150px' },
  { key: 'actions', label: '', align: 'right', width: '110px' },
];

function Total({ order }) {
  const inPesos = equivalenteEnArs(order.total, order.currency, order.exchange_rate);
  if (inPesos === null) return formatMoneda(order.total, order.currency);
  return (
    <div className={styles.montoDual}>
      <span className={styles.montoArsPrincipal}>{formatMoneda(inPesos, 'ARS')}</span>
      <span className={styles.montoUsdSecundario}>{formatMoneda(order.total, 'USD')}</span>
    </div>
  );
}

/** The day, and how close it is once the order is approved. */
function PaymentDate({ order }) {
  const midnight = new Date().setHours(0, 0, 0, 0);
  const days = order.payment_date ? Math.round((new Date(`${order.payment_date}T00:00`) - midnight) / 86400000) : null;
  return (
    <span className={styles.fechaPagoCell}>
      <span className={styles.tdSecondary}>{day(order.payment_date)}</span>
      {order.status === 'aprobado' && days !== null && days <= 7 && (
        <span className={days < 0 ? styles.badgeVencido : styles.badgeVenceUrgente}>
          <Clock size={11} /> {days < 0 ? `Vencido ${-days}d` : days === 0 ? 'Hoy' : `${days}d`}
        </span>
      )}
    </span>
  );
}

const TONES = { por_recibir: 'procesalInfo', recibido: 'procesalSuccess', controlado: 'procesalSuccess', faltantes_sin_res: 'procesalWarning', faltantes_con_res: 'procesalWarning' };

function Process({ order }) {
  if (!order.process) return <span className={styles.tdSecondary}>—</span>;
  return (
    <>
      <span className={`${styles.procesalBadge} ${styles[order.receiving ? 'procesalEnCurso' : TONES[order.process]]}`}>
        {ejeProcesalLabel(order.process, order.needs_pickup, order.receiving)}
      </span>
      {/* What happened; its detail also says how it goes on. */}
      {order.arrival_stopped && <div className={styles.tdSecondary}>{order.arrival_stopped.split(':')[0]}</div>}
    </>
  );
}

const CELLS = {
  number: (o) => <span className={styles.tdMono}>{o.number}</span>,
  company: (o) => o.company_name,
  supplier: (o) => o.supplier_name,
  currency: (o) => <span className={styles.tdMono}>{o.currency}</span>,
  total: (o) => <Total order={o} />,
  terms: (o) => <span className={styles.tdSecondary}>{o.payment_terms || '—'}</span>,
  date: (o) => <PaymentDate order={o} />,
  status: (o) => <EstadoBadge variant="new_order" estado={o.status} />,
  process: (o) => <Process order={o} />,
};

/** The orders made in Pricing: list, filters and the steps of each one. The detail opens with `?pedido=<id>`. */
export default function OrdersTab() {
  const { tienePermiso } = usePermisos();
  const canManage = tienePermiso('administracion.gestionar_ordenes_compra');
  const canDelete = tienePermiso('administracion.eliminar_compras_basura');
  const canApprove = tienePermiso('administracion.aprobar_ordenes_compra');
  const [searchParams, setSearchParams] = useSearchParams();
  const openId = Number(searchParams.get('pedido')) || null;

  const [options, setOptions] = useState(null);
  const [filters, setFilters] = useState(NO_FILTERS);
  const [page, setPage] = useState(1);
  const [reads, setReads] = useState(0);
  const [list, setList] = useState(null);
  const [error, setError] = useState(null);
  const [stepError, setStepError] = useState(null);
  const [running, setRunning] = useState([]); // {id, number, path} of each step that is running: approving may take
  const [form, setForm] = useState(null); // {order}
  const [onAccount, setOnAccount] = useState(null); // the order
  const [deleting, setDeleting] = useState(null); // {order, error, saving}
  const [asking, setAsking] = useState(null); // {order, step, title, reject}

  // One request for what was typed, not one per key.
  const wanted = useDebounce(JSON.stringify({ ...filters, page }), 300);

  useEffect(() => {
    let live = true;
    api
      .get(`${URL}/opciones`)
      .then(({ data }) => live && setOptions(data))
      .catch(() => live && setStepError('No se pudieron leer las empresas y los proveedores. Recargá la página.'));
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    let live = true;
    const params = Object.fromEntries(Object.entries(JSON.parse(wanted)).filter(([, value]) => value !== ''));
    if (!params.status) params.exclude_status = 'cancelado';
    api
      .get(URL, { params: { ...params, page_size: PAGE_SIZE } })
      .then(({ data }) => {
        if (!live) return;
        const last = Math.max(1, Math.ceil(data.total / PAGE_SIZE));
        if (params.page > last) {
          setPage(last); // the only one of the last page is not there any more
          return;
        }
        setList(data);
        setError(null);
      })
      .catch((err) => live && setError(apiErrorMessage(err, 'No se pudieron leer los pedidos.')));
    return () => {
      live = false;
    };
  }, [wanted, reads]);

  const readAgain = () => setReads((n) => n + 1);
  const filter = (name, value) => {
    setFilters((now) => ({ ...now, [name]: value }));
    setPage(1);
  };
  const show = (id) =>
    setSearchParams(
      (now) => {
        const next = new URLSearchParams(now);
        if (id) next.set('pedido', id);
        else next.delete('pedido');
        return next;
      },
      { replace: true },
    );

  const step = async (order, path) => {
    setRunning((now) => [...now, { id: order.id, number: order.number, path }]);
    setStepError(null);
    try {
      const { data } = await postStep(`${URL}/${order.id}/${path}`, {});
      const why = path === 'aprobar' && whyNotSent(data);
      if (why) setStepError(`${order.number} quedó aprobado, pero hubo un problema con Odoo: ${why} Se puede enviar desde su detalle.`);
    } catch (err) {
      setStepError(`${order.number}: ${apiErrorMessage(err, 'no se pudo cambiar el pedido.')}`);
    }
    setRunning((now) => now.filter((one) => one.id !== order.id));
    readAgain(); // after a refusal too: somebody else may have moved it
  };

  const edit = async (order) => {
    setStepError(null);
    try {
      const { data } = await api.get(`${URL}/${order.id}`);
      setForm({ order: data });
    } catch (err) {
      setStepError(apiErrorMessage(err, `No se pudo leer el pedido ${order.number}.`));
    }
  };

  const remove = async ({ motivo }) => {
    setDeleting((now) => ({ ...now, saving: true, error: null }));
    try {
      await api.delete(`${URL}/${deleting.order.id}`, { data: { reason: motivo } });
      setDeleting(null);
    } catch (err) {
      setDeleting((now) => ({ ...now, saving: false, error: apiErrorMessage(err, 'No se pudo eliminar el pedido.') }));
    }
    readAgain();
  };

  const renderActions = (order) => {
    const cancel = (title) => [Ban, 'Cancelar', styles.iconBtnDanger, () => setAsking({ order, step: 'cancelar', title })];
    const steps = {
      borrador: canManage && [
        ...(options ? [[Pencil, 'Editar', styles.iconBtn, () => edit(order)]] : []),
        [Send, 'Enviar a aprobación', styles.iconBtnPrimary, () => step(order, 'enviar-aprobacion')],
        cancel('Cancelar pedido'),
      ],
      pendiente_aprobacion: canApprove && [
        [Check, 'Aprobar', styles.iconBtnSuccess, () => step(order, 'aprobar')],
        [X, 'Rechazar', styles.iconBtnDanger, () => setAsking({ order, step: 'rechazar', title: 'Rechazar pedido', reject: true })],
      ],
      aprobado: canManage && !order.reception && (!order.receiving || order.arrival_stopped) && [
        ...(order.receiving ? [] : [cancel('Cancelar pedido aprobado')]),
        [Landmark, 'Cuenta corriente', styles.iconBtn, () => setOnAccount(order)],
      ],
      en_cuenta_corriente: canManage && !order.receiving && !order.reception && [
        [RotateCcw, 'Revertir cuenta corriente', styles.iconBtn, () => setAsking({ order, step: 'cuenta-corriente/revertir', title: `Revertir cuenta corriente — #${order.number}` })],
      ],
      rechazado: canManage && [[RotateCcw, 'Reabrir', styles.iconBtn, () => step(order, 'reabrir')]],
    };
    const all = [[Eye, 'Ver detalle', styles.iconBtn, () => show(order.id)], ...(steps[order.status] || [])];
    if (canDelete && order.can_delete) all.push([Trash2, 'Eliminar definitivamente', styles.iconBtnDanger, () => setDeleting({ order })]);
    return (
      <div className={styles.rowActions}>
        {all.map((action) => {
          const [Icon, label, look, run] = action;
          return (
            <button key={label} type="button" className={look} onClick={run} disabled={running.some((one) => one.id === order.id)} aria-label={label} title={label}>
              <Icon size={14} />
            </button>
          );
        })}
      </div>
    );
  };

  const select = (name, label, all, choices) => (
    <select className={styles.select} value={filters[name]} onChange={(e) => filter(name, e.target.value)} aria-label={label}>
      <option value="">{all}</option>
      {choices.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
    </select>
  );
  const date = (name, label) => (
    <input type="date" className={styles.input} value={filters[name]} onChange={(e) => filter(name, e.target.value)} title={label} aria-label={label} />
  );
  const search = (name, placeholder) => (
    <SearchInput value={filters[name]} onChange={(text) => filter(name, text)} placeholder={placeholder} size="sm" className={styles.searchWrapper} />
  );
  const approving = running.filter((one) => one.path === 'aprobar').map((one) => one.number);
  const pages = Math.ceil((list?.total ?? 0) / PAGE_SIZE);
  const { companies, suppliers, creators } = options ?? NO_OPTIONS;

  const unknown = list?.items.find((o) => o.payment_unknown)?.payment_unknown; // the same reason for all of them
  return (
    <div className={styles.container}>
      <FiltersBar
        actions={
          canManage && (
            <button type="button" className={styles.btnSuccess} onClick={() => setForm({ order: null })} disabled={!options}>
              <Plus size={14} /> Nuevo pedido
            </button>
          )
        }
      >
        {select('status', 'Filtrar por estado', 'Todos los estados', STATES)}
        {select('company_id', 'Filtrar por empresa', 'Todas las empresas', companies)}
        {select('supplier_id', 'Filtrar por proveedor', 'Todos los proveedores', suppliers)}
        {date('date_from', 'Desde')}
        {date('date_to', 'Hasta')}
        {search('number', 'Nº pedido…')}
        {search('product', 'Producto / EAN…')}
        {search('invoice', 'Nº factura…')}
        {select('created_by_id', 'Filtrar por usuario que creó el pedido', 'Creado por (todos)', creators)}
      </FiltersBar>

      {(error || stepError) && <div className={styles.errorBanner} role="alert">{error || stepError}</div>}
      {approving.length > 0 && <SlowApproval numbers={approving} />}
      {!list && !error && <LoadingBlock text="Cargando pedidos…" />}
      {unknown && !error && <div className={styles.errorBanner} role="status">{unknown} Mientras tanto, no se sabe qué pedidos están pagados.</div>}
      {list && !error && (
        <>
          <DataTable
            columns={COLUMNS}
            rows={list.items}
            renderCell={(order, { key }) => (key === 'actions' ? renderActions(order) : CELLS[key](order))}
            empty={{ icon: <Inbox size={28} strokeWidth={1.5} />, title: 'No hay pedidos con los filtros aplicados.' }}
            minWidth="1280px"
          />
          {pages > 1 && (
            <div className={styles.pagination}>
              <span>{list.total} pedidos — Página {page} de {pages}</span>
              <div className={styles.paginationBtns}>
                <button type="button" className={styles.pageBtn} onClick={() => setPage(page - 1)} disabled={page === 1} aria-label="Página anterior">
                  <ChevronLeft size={14} />
                </button>
                <button type="button" className={styles.pageBtn} onClick={() => setPage(page + 1)} disabled={page >= pages} aria-label="Página siguiente">
                  <ChevronRight size={14} />
                </button>
              </div>
            </div>
          )}
        </>
      )}

      {form && (
        <OrderForm
          order={form.order}
          options={options}
          onClose={(saved) => {
            setForm(null);
            if (saved) readAgain();
          }}
        />
      )}
      {openId && options && (
        <OrderDetail key={openId} orderId={openId} options={options} onOpen={show} onChanged={readAgain} onClose={() => show(null)} />
      )}
      {onAccount && (
        <OnAccountDialog
          number={onAccount.number}
          onClose={() => setOnAccount(null)}
          onConfirm={async () => {
            await api.post(`${URL}/${onAccount.id}/cuenta-corriente`, {});
            setOnAccount(null);
            readAgain();
          }}
        />
      )}
      <ModalConfirmarEliminacion
        open={deleting !== null}
        titulo="Eliminar pedido definitivamente"
        entidadTipo="pedido"
        entidadNumero={deleting?.order.number}
        sourceText={deleting ? [deleting.order.number, deleting.order.supplier_name, deleting.order.company_name] : ''}
        loading={Boolean(deleting?.saving)}
        error={deleting?.error}
        onClose={() => setDeleting(null)}
        onConfirm={remove}
      />
      {asking && (
        <ReasonDialog
          title={asking.title}
          reject={asking.reject}
          onClose={() => {
            setAsking(null);
            readAgain(); // it may have been done without its answer arriving
          }}
          onConfirm={async (body) => {
            await postStep(`${URL}/${asking.order.id}/${asking.step}`, body);
            setAsking(null);
            readAgain();
          }}
        />
      )}
    </div>
  );
}
