import { useEffect, useState } from 'react';
import { Package } from 'lucide-react';
import { useDebounce } from '../../hooks/useDebounce';
import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import LoadingBlock from '../compras/_shared/LoadingBlock';
import styles from '../compras/TabRecepcionDeposito.module.css';
import ReceptionOrder from './ReceptionOrder';
import { URL } from './orderFields';

const PAGE_SIZE = 200;
const TABS = [
  ['por_recibir', 'Por recibir'],
  ['recibido', 'Sin controlar'],
  ['faltantes_sin_res', 'Con faltantes'],
  ['faltantes_con_res', 'Faltantes con resolución'],
  ['controlado', 'Controlados'],
];
const TEXTS = [
  ['supplier', 'Proveedor', 'Contiene…'],
  ['number', 'Pedido', 'N-…'],
  ['product', 'Producto / EAN', 'Contiene…'],
  ['invoice', 'Factura', 'Número…'],
  ['company', 'Empresa', 'Contiene…'],
];
const NO_FILTERS = { supplier: '', number: '', product: '', created_by_id: '', invoice: '', company: '' };

/** Depósito of the orders made in Pricing: what is to arrive, and the count of what arrived. `onSerials(purchase)`
 * goes to load the serials of one. */
export default function ReceptionTab({ onSerials }) {
  const [process, setProcess] = useState('por_recibir');
  const [onAccount, setOnAccount] = useState(true);
  const [filters, setFilters] = useState(NO_FILTERS);
  const [creators, setCreators] = useState([]);
  const [reads, setReads] = useState(0);
  const [list, setList] = useState(null); // {process, items, total}
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState('');
  const typed = useDebounce(JSON.stringify(filters), 300);

  useEffect(() => {
    let live = true;
    api
      .get(`${URL}/opciones`)
      .then(({ data }) => live && setCreators(data.creators))
      .catch(() => {}); // the list works without that filter
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    let live = true;
    const params = Object.fromEntries(Object.entries(JSON.parse(typed)).filter(([, value]) => value.trim() !== ''));
    if (process === 'por_recibir' && !onAccount) params.exclude_status = 'en_cuenta_corriente';
    api
      .get(URL, { params: { ...params, process, page_size: PAGE_SIZE } })
      .then(({ data }) => {
        if (!live) return;
        setList({ ...data, process });
        setError(null);
      })
      .catch((err) => live && setError(apiErrorMessage(err, 'Probá de nuevo en un rato.')));
    return () => {
      live = false;
    };
  }, [typed, process, onAccount, reads]);

  const filter = (name) => (e) => setFilters((now) => ({ ...now, [name]: e.target.value }));
  const shown = list?.process === process ? list : null; // never the orders of the tab before
  const field = ([name, label, placeholder]) => (
    <label className={styles.filterField} key={name}>
      <span className={styles.filterLabel}>{label}</span>
      <input className={styles.filterInput} value={filters[name]} onChange={filter(name)} placeholder={placeholder} maxLength={100} />
    </label>
  );
  return (
    <div className={styles.container}>
      <div className={styles.pageHeader}><Package size={20} aria-hidden="true" /> Recepción de Depósito</div>
      <div role="status" className="sr-only">{copied}</div>
      <div className={styles.filterTabs} role="tablist" aria-label="Filtrar pedidos">
        {TABS.map(([id, label]) => (
          <button key={id} type="button" role="tab" aria-selected={process === id} className={`${styles.filterTab} ${process === id ? styles.filterTabActive : ''}`} onClick={() => setProcess(id)}>
            {label}
          </button>
        ))}
      </div>
      {process === 'por_recibir' && (
        <label className={styles.ccToggle}>
          <input type="checkbox" checked={onAccount} onChange={(e) => setOnAccount(e.target.checked)} /> Incluir cuenta corriente
        </label>
      )}
      <div className={styles.filterBar}>
        {TEXTS.slice(0, 3).map(field)}
        <label className={styles.filterField}>
          <span className={styles.filterLabel}>Creado por</span>
          <select className={styles.filterInput} value={filters.created_by_id} onChange={filter('created_by_id')}>
            <option value="">Todos</option>
            {creators.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
        {TEXTS.slice(3).map(field)}
      </div>
      {error && <div className={styles.errorBanner} role="alert">No se pueden mostrar estos pedidos. {error}</div>}
      {!shown && !error && <LoadingBlock text="Cargando pedidos…" />}
      {shown?.notice && !error && <div className={styles.errorBanner} role="status">Los pedidos pagados no se pueden mostrar. {shown.notice}</div>}
      {shown && !error && !shown.notice && shown.items.length === 0 && <div className={styles.emptyState}>No hay pedidos en esta etapa con los filtros aplicados.</div>}
      {shown && !error && (
        <div className={styles.accordionList}>
          {shown.items.map((order) => <ReceptionOrder key={order.id} order={order} onChanged={() => setReads((n) => n + 1)} onCopied={setCopied} onSerials={onSerials} />)}
        </div>
      )}
      {shown?.total > PAGE_SIZE && <div className={styles.emptyState}>Se ven los {PAGE_SIZE} más nuevos de {shown.total}: usá los filtros para encontrar otro.</div>}
    </div>
  );
}
