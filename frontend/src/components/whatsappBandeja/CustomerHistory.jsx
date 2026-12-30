import { useId, useState } from 'react';
import ModalTesla from '../ModalTesla';
import { ROW_LABELS, SOURCES, merge, useHistoryPages } from './customerHistory';
import { cuando, pesos } from './formato';
import bandeja from './WhatsappBandeja.module.css';
import styles from './CustomerHistory.module.css';

const LATEST = 5;
// Enough for the latest ones although some are doubtful, which the panel leaves for "Ver todo".
const PANEL_PAGE = 20;
const PAGE = 50;
// The ones that sell: an order not invoiced yet or a guarantee adds nothing to the total.
const SELLING = ['fuera', 'ml', 'tn'];
const ML_NOTE = 'Puede faltar alguna venta de Mercado Libre que no se pudo unir a ningún cliente.';

const fullDay = (day) => (day ? day.split('-').reverse().join('/') : 'Sin fecha');
const listed = (names) => new Intl.ListFormat('es').format(names);

function Operation({ row, day, detail = [] }) {
  const facts = [day, ...detail, row.doubt].filter(Boolean);
  return (
    <li className={styles.row}>
      <span className={styles.source}>{ROW_LABELS[row.source]}</span>
      <div className={styles.what}>
        <span className={styles.title}>{row.title}</span>
        <span className={styles.facts}>
          {facts.join(' · ')}
          {row.tags.map((t) => (
            <span key={t.text} className={`${bandeja.chip} ${bandeja[`tono_${t.tone}`]}`}>
              {t.text}
            </span>
          ))}
        </span>
      </div>
      {row.amount !== null && row.amount !== undefined && (
        <span className={`${styles.amount} ${row.void ? styles.void : ''}`}>{pesos(row.amount)}</span>
      )}
    </li>
  );
}

/** Which sources did not load, never shown as "there is nothing", and the way to ask them again. */
function Failed({ pages, sources, load }) {
  const failed = sources.filter((s) => pages[s]?.error);
  if (!failed.length) return null;
  return (
    <div className={styles.failed} role="alert">
      <span>
        No se pudo cargar {listed(failed.map((s) => SOURCES[s]))}.{failed.length < sources.length && ' Lo demás está completo.'}
      </span>
      <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => failed.forEach(load)}>
        Reintentar
      </button>
    </div>
  );
}

function AllHistory({ chatId, custId, customer, sources, onClose }) {
  const ids = useId();
  const [filter, setFilter] = useState(null);
  const { pages, load } = useHistoryPages(chatId, sources, { recent: false, limit: PAGE });
  const shown = filter ? [filter] : sources;
  const { rows, doubtful, next } = merge(pages, shown);
  const loading = shown.some((s) => !pages[s] || pages[s].loading);
  const failed = shown.some((s) => pages[s]?.error);
  return (
    <ModalTesla isOpen onClose={onClose} title={`Historial de ${customer}`} subtitle={`Cliente ${custId}`} size="lg">
      <div className={styles.all}>
        {sources.length > 1 && (
          <div className={bandeja.filtros} role="group" aria-label="Origen">
            {[null, ...sources].map((s) => (
              <button
                key={s ?? 'all'}
                type="button"
                className={`${bandeja.filtro} ${filter === s ? bandeja.filtroOn : ''}`}
                aria-pressed={filter === s}
                onClick={() => setFilter(s)}
              >
                {s ? SOURCES[s] : 'Todo'}
              </button>
            ))}
          </div>
        )}
        <Failed pages={pages} sources={shown} load={load} />
        {rows.length > 0 && (
          <ul className={styles.list} aria-label="Operaciones">
            {rows.map((r) => (
              <Operation key={r.key} row={r} day={fullDay(r.day)} detail={r.detail} />
            ))}
          </ul>
        )}
        {loading ? (
          <p className={bandeja.panelNota} role="status">
            Cargando…
          </p>
        ) : (
          !rows.length && !failed && !next.length && <p className={bandeja.panelNota}>Sin operaciones.</p>
        )}
        {next.length > 0 && !loading && (
          <div className={styles.more}>
            <span className={bandeja.panelNota}>Se ven {rows.length}. Hay más.</span>
            <button type="button" className="btn-tesla outline-subtle-primary sm" onClick={() => next.forEach(load)}>
              Ver más
            </button>
          </div>
        )}
        {shown.includes('ml') && <p className={bandeja.panelNota}>{ML_NOTE}</p>}
        {doubtful.length > 0 && (
          <section className={styles.doubtful} aria-labelledby={`${ids}-doubtful`}>
            <h3 id={`${ids}-doubtful`}>Pueden ser de este cliente</h3>
            <p className={bandeja.panelNota}>No es seguro, por eso van aparte y no suman en el total.</p>
            <ul className={styles.list} aria-labelledby={`${ids}-doubtful`}>
              {doubtful.map((r) => (
                <Operation key={r.key} row={r} day={fullDay(r.day)} detail={r.detail} />
              ))}
            </ul>
          </section>
        )}
      </div>
    </ModalTesla>
  );
}

function Figures({ pages, sources, now }) {
  const selling = sources.filter((s) => SELLING.includes(s));
  if (!selling.length) return null;
  const read = selling.map((s) => pages[s]);
  const pending = read.some((p) => !p || p.loading);
  const known = read.filter((p) => p?.count !== undefined);
  const last = known.map((p) => p.last_purchase).filter(Boolean).sort().at(-1);
  const figure = (value) => (pending ? '…' : value);
  // With a source missing the figures would look complete and be lower: none is shown.
  if (!pending && known.length < read.length) return null;
  return (
    <div className={`${bandeja.kpis} ${styles.figures}`}>
      <div className={bandeja.kpi}>
        <span>Total con IVA</span>
        <strong>{figure(pesos(known.reduce((sum, p) => sum + p.total, 0)))}</strong>
      </div>
      <div className={bandeja.kpi}>
        <span>Compras</span>
        <strong>{figure(known.reduce((sum, p) => sum + p.purchases, 0))}</strong>
      </div>
      <div className={bandeja.kpi}>
        <span>Última compra</span>
        <strong>{figure(last ? cuando(`${last}T12:00:00-03:00`, now) : '—')}</strong>
      </div>
    </div>
  );
}

/**
 * The customer's history in the chat's panel (owner 03/12: "con todo el historial de operaciones del cliente"): what
 * they bought in the last 12 months and the latest operations, from the sources this user may already see on their own
 * screens (`sources`, never empty). "Ver todo" opens the whole list. Mount it with a `key` of the chat and customer.
 */
export default function CustomerHistory({ chatId, custId, customer, sources, now }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const { pages, load } = useHistoryPages(chatId, sources, { recent: true, limit: PANEL_PAGE });
  const { rows, doubtful } = merge(pages, sources);
  const loading = sources.some((s) => !pages[s] || pages[s].loading);
  const failed = sources.some((s) => pages[s]?.error);
  const sells = sources.some((s) => SELLING.includes(s));
  return (
    <section className={bandeja.panelSeccion} aria-labelledby={id}>
      <div className={styles.head}>
        <h3 id={id}>Historial · últimos 12 meses</h3>
        <button type="button" className="btn-tesla outline-subtle-primary sm" aria-haspopup="dialog" onClick={() => setOpen(true)}>
          Ver todo
        </button>
      </div>
      <Figures pages={pages} sources={sources} now={now} />
      <Failed pages={pages} sources={sources} load={load} />
      {rows.length > 0 && (
        <ul className={styles.list} aria-label="Últimas operaciones">
          {rows.slice(0, LATEST).map((r) => (
            <Operation key={r.key} row={r} day={r.day ? cuando(`${r.day}T12:00:00-03:00`, now) : 'Sin fecha'} />
          ))}
        </ul>
      )}
      {loading && (
        <p className={bandeja.panelNota} role="status">
          Cargando historial…
        </p>
      )}
      {!loading && !failed && !rows.length && <p className={bandeja.panelNota}>Sin operaciones en los últimos 12 meses.</p>}
      {!loading && doubtful.length > 0 && (
        <p className={bandeja.panelNota}>Hay operaciones que pueden ser de este cliente y no son seguras: están en «Ver todo».</p>
      )}
      {sells && (
        <p className={bandeja.panelNota}>
          El total no suma lo que falta facturar ni lo que no es seguro.{sources.includes('ml') && ` ${ML_NOTE}`}
        </p>
      )}
      {open && <AllHistory chatId={chatId} custId={custId} customer={customer} sources={sources} onClose={() => setOpen(false)} />}
    </section>
  );
}
