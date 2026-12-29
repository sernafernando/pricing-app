import { useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, Eye, Inbox, X } from 'lucide-react';
import api from '../../services/api';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import DataTable from '../compras/_shared/DataTable';
import EstadoBadge from '../compras/_shared/EstadoBadge';
import LoadingBlock from '../compras/_shared/LoadingBlock';
import { formatMoneda } from '../compras/_shared/formatMoneda';
import styles from '../compras/TabPapelera.module.css';

const URL = '/administracion/compras-nuevas/papelera';
const PAGE_SIZE = 50;
const WHEN = new Intl.DateTimeFormat('es-AR', { dateStyle: 'short', timeStyle: 'short', timeZone: 'America/Argentina/Buenos_Aires' });
const COLUMNS = [
  { key: 'number', label: 'Número', width: '160px' },
  { key: 'company', label: 'Empresa', width: '140px' },
  { key: 'supplier', label: 'Proveedor' },
  { key: 'total', label: 'Monto', align: 'right', width: '140px' },
  { key: 'status', label: 'Estado original', width: '140px' },
  { key: 'who', label: 'Eliminado por', width: '140px' },
  { key: 'when', label: 'Fecha', width: '140px' },
  { key: 'reason', label: 'Motivo' },
  { key: 'actions', label: '', align: 'right', width: '60px' },
];

/** The orders deleted for good. They can be looked at, not brought back. */
export default function TrashTab() {
  const [page, setPage] = useState(1);
  const [list, setList] = useState(null);
  const [error, setError] = useState(null);
  const [open, setOpen] = useState(null); // {number, snapshot}

  useEffect(() => {
    let live = true;
    api
      .get(URL, { params: { page, page_size: PAGE_SIZE } })
      .then(({ data }) => live && setList(data))
      .catch((err) => live && setError(apiErrorMessage(err, 'No se pudo leer la papelera.')));
    return () => {
      live = false;
    };
  }, [page]);

  const look = async (one) => {
    setError(null);
    try {
      const { data } = await api.get(`${URL}/${one.id}`);
      setOpen(data);
    } catch (err) {
      setError(apiErrorMessage(err, `No se pudo leer el pedido ${one.number}.`));
    }
  };

  const cells = {
    number: (o) => <span className={styles.tdMono}>{o.number}</span>,
    company: (o) => o.company_name,
    supplier: (o) => o.supplier_name,
    total: (o) => formatMoneda(o.total, o.currency),
    status: (o) => <EstadoBadge variant="pedido" ejePago estado={o.status} />,
    who: (o) => o.deleted_by_name,
    when: (o) => <span className={styles.tdSecondary}>{WHEN.format(new Date(o.created_at))}</span>,
    reason: (o) => <span className={styles.tdMotivo} title={o.reason}>{o.reason}</span>,
    actions: (o) => (
      <button type="button" className={styles.iconBtn} onClick={() => look(o)} aria-label={`Ver cómo era ${o.number}`} title="Ver cómo era">
        <Eye size={14} />
      </button>
    ),
  };
  const pages = Math.ceil((list?.total ?? 0) / PAGE_SIZE);
  return (
    <div className={styles.container}>
      {error && <div className={styles.errorBanner} role="alert">{error}</div>}
      {!list && !error && <LoadingBlock text="Cargando papelera…" />}
      {list && (
        <DataTable
          columns={COLUMNS}
          rows={list.items}
          renderCell={(row, { key }) => cells[key](row)}
          empty={{ icon: <Inbox size={28} strokeWidth={1.5} />, title: 'La papelera está vacía.' }}
          minWidth="1200px"
        />
      )}
      {pages > 1 && (
        <div className={styles.pagination}>
          <span>{list.total} pedidos — Página {page} de {pages}</span>
          <div className={styles.paginationBtns}>
            <button type="button" className={styles.pageBtn} onClick={() => setPage(page - 1)} disabled={page === 1} aria-label="Página anterior"><ChevronLeft size={14} /></button>
            <button type="button" className={styles.pageBtn} onClick={() => setPage(page + 1)} disabled={page >= pages} aria-label="Página siguiente"><ChevronRight size={14} /></button>
          </div>
        </div>
      )}
      {open && (
        <div className={styles.modalOverlay}>
          <div className={styles.modalContent} role="dialog" aria-modal="true" aria-label={`Pedido eliminado ${open.number}`}>
            <div className={styles.modalHeader}>
              <span className={styles.modalTitle}>Pedido eliminado {open.number}</span>
              <button type="button" className={styles.modalCloseBtn} onClick={() => setOpen(null)} aria-label="Cerrar"><X size={18} /></button>
            </div>
            <div className={styles.metaGroup}>
              <div className={styles.metaLabel}>Motivo</div>
              <div className={styles.motivoBlock}>{open.reason}</div>
            </div>
            <div className={styles.metaGroup}>
              <div className={styles.metaLabel}>Cómo era</div>
              <pre className={styles.snapshotPre}>{JSON.stringify(open.snapshot, null, 2)}</pre>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
